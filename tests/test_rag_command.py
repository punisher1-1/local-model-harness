"""The /rag command: rag_search is the first tool call for that one message."""
import json

import httpx
import pytest

from rag_tool import RagStore, search_command
from test_app import setup, ask, HEADERS
from test_decision_gate import scorer, decision_url  # noqa: F401 (fixture)
from test_mcp_selection import vault  # noqa: F401 (fixture)
from test_research import completion, tool

PASSAGE = {"results": [{"title": "ADManager", "locator": "p. 44", "text": "Bulk users."}], "weak": False, "collections": ["it help"]}
FORCED = {"type": "function", "function": {"name": "rag_search"}}
PROFILE = {"client_tools": True, "mcp_servers": ["vault", "rag"], "mcp_default": []}


@pytest.fixture
def rag(monkeypatch):
    monkeypatch.setenv("HARNESS_RAG_URL", "http://rag:8100")
    monkeypatch.setenv("HARNESS_RAG_TOKEN", "r" * 32)
    sent = []

    async def fake(self, args):
        sent.append(args)
        if args.get("collection") not in (None, "it help"):
            return {"error": "unknown_collection", "collections": ["it help"]}
        return PASSAGE
    monkeypatch.setattr(RagStore, "call", fake)
    return sent


def model(rounds, first=None):
    """Search when a call is forced (finish_reason "stop", as vLLM reports it), then answer."""
    def backend(request):
        if request.url.path != "/v1/chat/completions":
            return None
        body = json.loads(request.content)
        rounds.append(body)
        if first is not None and len(rounds) == 1:
            return first
        if isinstance(body.get("tool_choice"), dict):
            return completion({"role": "assistant", "tool_calls": [tool("rag_search", {"query": "bulk users"})]}, "stop")
        return completion({"role": "assistant", "content": "Answer."})
    return backend


def say(text, *earlier):
    return {"messages": [*earlier, {"role": "user", "content": text}]}


def test_command_forces_one_search_then_the_model_chooses(tmp_path, vault, rag):  # noqa: F811
    rounds = []
    client, _ = setup(tmp_path, PROFILE, handler=model(rounds))
    with client:
        r = ask(client, **say("/rag How do I create bulk users?"))
    assert r.status_code == 200 and "MCP activity (Knowledge base): rag_search" in r.text
    # On for this message although the chat has no tools selected; the vault stays off.
    assert r.headers["x-harness-mcp"] == "rag"
    assert rounds[0]["tool_choice"] == FORCED and [t["function"]["name"] for t in rounds[0]["tools"]] == ["rag_search"]
    assert rounds[0]["messages"][-1]["content"] == "How do I create bulk users?"
    assert "asked for a knowledge base search with /rag" in rounds[0]["messages"][0]["content"]
    assert rounds[1]["tool_choice"] == "auto" and rag == [{"query": "bulk users"}]


def test_other_selected_tools_stay_available_after_the_search(tmp_path, vault, rag):  # noqa: F811
    rounds = []
    client, _ = setup(tmp_path, PROFILE, handler=model(rounds))
    with client:
        r = client.post("/v1/chat/completions", headers={**HEADERS, "X-Harness-MCP": "vault"},
                        json={"model": "local", **say("/rag bulk users")})
    assert r.headers["x-harness-mcp"] == "vault,rag"
    assert {"rag_search", "vault_search"} <= {t["function"]["name"] for t in rounds[1]["tools"]}


def test_quoted_collection_scopes_the_first_search(tmp_path, vault, rag):  # noqa: F811
    client, _ = setup(tmp_path, PROFILE, handler=model([]))
    with client:
        assert ask(client, **say('/rag "it help" bulk users')).status_code == 200
    assert rag == [{"query": "bulk users", "collection": "it help"}]


def test_quoted_phrase_that_is_no_collection_searches_everything(tmp_path, vault, rag):  # noqa: F811
    rounds = []
    client, _ = setup(tmp_path, PROFILE, handler=model(rounds))
    with client:
        assert ask(client, **say('/rag "Access denied" when joining the domain')).status_code == 200
    assert rag == [{"query": "bulk users", "collection": "Access denied"}, {"query": "bulk users"}]
    assert rounds[0]["messages"][-1]["content"] == '"Access denied" when joining the domain'
    result = json.loads(rounds[1]["messages"][-1]["content"])
    assert result["results"] and "not a collection" in result["note"]


def test_only_a_leading_command_in_the_latest_message_counts(tmp_path, vault, rag):  # noqa: F811
    rounds = []
    client, _ = setup(tmp_path, PROFILE, handler=model(rounds))
    old = ({"role": "user", "content": "/rag old"}, {"role": "assistant", "content": "Done"})
    with client:
        for body in (say("And then?", *old), say("What does /rag do?"), say("/ragged edges")):
            assert ask(client, **body).headers["x-harness-mcp"] == "none"
    assert rag == []


def test_works_after_a_picked_workflow():
    assert search_command([{"role": "user", "content": "/rag\nWhat is a GPO?"}]) == ([{"role": "user", "content": "What is a GPO?"}], {})


def test_gate_cannot_drop_the_search(tmp_path, vault, rag, decision_url):  # noqa: F811
    asked = []
    client, _ = setup(tmp_path, {**PROFILE, "mcp_default": ["vault", "rag"], "decision_gate": {"enabled": True, "memory": False, "servers": ["vault", "rag"]}},
                      handler=scorer({"vault": 0.1, "rag": 0.1}, asked, model([])))
    with client:
        r = ask(client, **say("/rag bulk users"))
        assert r.headers["x-harness-mcp"] == "rag" and list(asked[0]["questions"]) == ["vault"]
        assert ask(client, **say("bulk users")).headers["x-harness-mcp"] == "none"


def test_refusals(tmp_path, vault, rag):  # noqa: F811
    client, calls = setup(tmp_path, PROFILE)
    with client:
        assert "Add a question" in ask(client, **say("/rag  ")).text
        assert ask(client, **say("/rag x"), tool_choice="none").status_code == 400
    (tmp_path / "b").mkdir()
    other, more = setup(tmp_path / "b", {"client_tools": True, "mcp_servers": ["vault"]})
    with other:
        r = ask(other, **say("/rag x"))
        assert r.status_code == 400 and "no knowledge base search" in r.text
    assert not calls and not more


def test_a_model_that_skips_the_search_is_an_error_not_an_answer(tmp_path, vault, rag):  # noqa: F811
    client, _ = setup(tmp_path, PROFILE, handler=model([], completion({"role": "assistant", "content": "From memory."})))
    with client:
        r = ask(client, **say("/rag x"))
    assert r.status_code == 502 and "forced_search_not_followed" in r.text


def test_streaming_forces_the_search_too(tmp_path, vault, rag):  # noqa: F811
    def event(delta, finish=None):
        return "data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                                      "usage": {"completion_tokens": 5}}) + "\n\n"

    def backend(request):
        if request.url.path != "/v1/chat/completions":
            return None
        if isinstance(json.loads(request.content)["tool_choice"], dict):
            body = event({"tool_calls": [{"index": 0, **tool("rag_search", {"query": "bulk users"})}]}, "stop")
        else:
            body = event({"content": "Answer."}, "stop")
        return httpx.Response(200, text=body + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
    client, _ = setup(tmp_path, PROFILE, handler=backend)
    with client:
        r = ask(client, stream=True, **say("/rag bulk users"))
    assert "Answer." in r.text and "): rag_search" in r.text and len(rag) == 1
