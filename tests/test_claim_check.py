"""The /check command: one claim, a clean context, and a verdict the harness stands behind."""
import json

import httpx
import pytest

from claim_check import check_command, judge
from code_mcp import CodeStore
from test_app import setup, ask, HEADERS
from test_decision_gate import scorer, decision_url  # noqa: F401 (fixture)
from test_research import completion, tool

PROFILE = {"client_tools": True, "mcp_servers": ["code"], "mcp_default": [], "claim_check": True}
CLAIM = "Hawaii reaches January 1 before Maine."


def closing(verdict, basis, evidence="Hawaii 10:00Z, Maine 05:00Z."):
    return f"Working it out.\n\nEVIDENCE: {evidence}\nBASIS: {basis}\nVERDICT: {verdict}"


@pytest.fixture
def code(monkeypatch):
    monkeypatch.setenv("HARNESS_CODE_MCP_URL", "http://code/mcp")
    monkeypatch.setenv("HARNESS_CODE_MCP_TOKEN", "c" * 32)
    result = {"stdout": "10:00Z 05:00Z\n", "stderr": "", "exit_code": 0, "timed_out": False, "output_limit": False, "truncated": False}

    async def fake(self, name, args):
        return dict(result)
    monkeypatch.setattr(CodeStore, "execute", fake)
    return result


def model(rounds, answer, runs=1):
    def backend(request):
        if request.url.path != "/v1/chat/completions":
            return None
        rounds.append(json.loads(request.content))
        if len(rounds) <= runs:
            return completion({"role": "assistant", "tool_calls": [tool("python_run", {"code": "print(1)"}, f"c{len(rounds)}")]}, "tool_calls")
        return answer if isinstance(answer, httpx.Response) else completion({"role": "assistant", "content": answer})
    return backend


def say(text, *earlier):
    return {"messages": [*earlier, {"role": "user", "content": text}]}


def reply(r):
    assert r.status_code == 200, r.text
    return r.json()["choices"][0]["message"]


def test_only_the_claim_reaches_the_model(tmp_path, code):
    rounds = []
    client, _ = setup(tmp_path, PROFILE, handler=model(rounds, closing("REFUTED", "TOOL")))
    earlier = ({"role": "user", "content": "Who is first?"}, {"role": "assistant", "content": "Hawaii, obviously."})
    with client:
        r = client.post("/v1/chat/completions", headers={**HEADERS, "X-Harness-MCP": "none"}, json={"model": "local", **say("/check " + CLAIM, *earlier)})
    message = reply(r)
    assert message["content"].startswith(f"**Refuted**\n\n> {CLAIM}\n\nHawaii 10:00Z, Maine 05:00Z.\n\n*Settled by a Python run.*")
    assert "MCP activity (Python sandbox): python_run" in message["content"] and "VERDICT" not in message["content"]
    assert "Working it out." in message["reasoning_content"]
    system, user = rounds[0]["messages"]
    assert user["content"].endswith("CLAIM: " + CLAIM) and "obviously" not in json.dumps(rounds)
    assert "Server policy" not in system["content"] and "python_run" in system["content"]
    assert r.headers["x-harness-mcp"] == "code" and [t["function"]["name"] for t in rounds[0]["tools"]] == ["python_run"]


@pytest.mark.parametrize("answer,runs,verdict,says", [
    (closing("SUPPORTED", "WORKED"), 0, "Supported", "steps worked out"),
    (closing("UNVERIFIED", "MEMORY"), 0, "Couldn't verify", "not a sign"),
    (closing("SUPPORTED", "MEMORY"), 1, "Couldn't verify", "only from memory"),
    (closing("SUPPORTED", "TOOL"), 0, "Couldn't verify", "no Python run returned"),
    ("I think it is fine.", 1, "Couldn't verify", "without a usable verdict"),
    ("VERDICT: SUPPORTED", 1, "Couldn't verify", "without a usable verdict"),
])
def test_harness_decides_the_verdict(tmp_path, code, answer, runs, verdict, says):
    client, _ = setup(tmp_path, PROFILE, handler=model([], answer, runs))
    with client:
        content = reply(ask(client, **say("/check " + CLAIM)))["content"]
    assert content.startswith(f"**{verdict}**") and says in content


@pytest.mark.parametrize("change", [{"exit_code": 1}, {"timed_out": True}, {"stdout": " \n"}])
def test_a_run_that_showed_nothing_is_not_evidence(tmp_path, code, change):
    code.update(change)
    client, _ = setup(tmp_path, PROFILE, handler=model([], closing("SUPPORTED", "TOOL")))
    with client:
        assert reply(ask(client, **say("/check " + CLAIM)))["content"].startswith("**Couldn't verify**")


def test_closing_lines_may_carry_markup_and_the_last_ones_count():
    text = "VERDICT: SUPPORTED\n\n**EVIDENCE:** 4 is not 5.\n- **BASIS**: `WORKED`\n**VERDICT: REFUTED**"
    assert judge(text, [])[:2] == ("REFUTED", "4 is not 5.")


def test_running_out_of_output_is_a_result_not_an_error(tmp_path, code):
    cut = completion({"role": "assistant", "content": "Still going"}, "length")
    client, _ = setup(tmp_path, PROFILE, handler=model([], cut))
    with client:
        content = reply(ask(client, **say("/check " + CLAIM)))["content"]
        assert content.startswith(f"**Couldn't verify**\n\n> {CLAIM}") and "output limit" in content and "python_run" in content
    (tmp_path / "b").mkdir()
    client, _ = setup(tmp_path / "b", PROFILE, handler=model([], cut, 0))
    with client:
        r = client.post("/v1/chat/completions", headers={**HEADERS, "X-Harness-MCP": "code"}, json={"model": "local", **say("Hi")})
        assert r.status_code == 400 and "output limit" in r.text


def test_an_overruled_verdict_never_streams_as_the_answer(tmp_path, code):
    def event(delta, finish=None):
        return "data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}], "usage": {"completion_tokens": 5}}) + "\n\n"

    def backend(request):
        if request.url.path != "/v1/chat/completions":
            return None
        body = event({"content": "x" * 300 + "\n"}) + event({"content": closing("SUPPORTED", "MEMORY")}, "stop") + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    client, _ = setup(tmp_path, PROFILE, handler=backend)
    with client:
        r = ask(client, stream=True, **say("/check " + CLAIM))
    deltas = [c["delta"] for line in r.text.splitlines() if line.startswith("data: {") for c in json.loads(line[6:]).get("choices", [])]
    content = "".join(d.get("content") or "" for d in deltas)
    assert content.startswith("**Couldn't verify**") and "VERDICT" not in content
    assert "VERDICT: SUPPORTED" in "".join(d.get("reasoning_content") or "" for d in deltas)


def test_the_gate_and_workflow_do_not_apply(tmp_path, code, decision_url):  # noqa: F811
    asked, rounds = [], []
    client, _ = setup(tmp_path, {**PROFILE, "decision_gate": {"enabled": True, "memory": False, "servers": ["code"]}},
                      handler=scorer({"code": 0.1}, asked, model(rounds, closing("REFUTED", "TOOL"))))
    with client:
        r = ask(client, **say("/check " + CLAIM))
    assert r.headers["x-harness-mcp"] == "code" and not asked


def test_off_by_default_and_refusals(tmp_path, code):
    client, calls = setup(tmp_path, {k: v for k, v in PROFILE.items() if k != "claim_check"})
    with client:
        r = ask(client, **say("/check " + CLAIM))
        assert r.status_code == 400 and "not turned on" in r.text
    (tmp_path / "b").mkdir()
    client, more = setup(tmp_path / "b", PROFILE)
    with client:
        for text in ("/check", "/check  ", "/check " + "x" * 2001, '/check <document name="a.md">\nBody\n</document>\n\nx'):
            assert ask(client, **say(text)).status_code == 400
        assert ask(client, **say("/check x"), tool_choice="none").status_code == 400
        image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}, {"type": "text", "text": "/check x"}]
        assert ask(client, messages=[{"role": "user", "content": image}]).status_code == 400
    assert not calls and not more


def test_only_a_leading_command_in_the_latest_message_counts():
    for text in ("What does /check do?", "/checklist for a move"):
        assert check_command([{"role": "user", "content": text}]) is None
    old = [{"role": "user", "content": "/check x"}, {"role": "assistant", "content": "**Refuted**"}, {"role": "user", "content": "Why?"}]
    assert check_command(old) is None
    assert check_command([{"role": "user", "content": "/check\n 2+2=5 "}]) == "2+2=5"


def test_needs_the_sandbox(tmp_path):
    client, _ = setup(tmp_path, {"client_tools": True, "claim_check": True})
    with pytest.raises(ValueError, match="claim_check requires the code MCP server"):
        with client:
            pass
