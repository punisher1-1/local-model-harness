"""Settings > Test model: an admin-set second endpoint that `backend: test` profiles chat through."""
import json

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from app import Profile, create_app
from test_oidc import CLIENT, ISSUER, KEY, REDIRECT, UI, Provider, grants, sign_in

ENDPOINT = {"base_url": "http://trial.test:8001/v1/", "model": "inkling-2-mini", "api_key": "trial-secret", "context_window": 32768}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    (tmp_path / "prompt.md").write_text("Server policy")
    main = {"backend_model": "actual-model", "system_prompt_file": "prompt.md", "token_count_mode": "vllm"}
    trial = {"backend_model": "unused", "backend": "test", "system_prompt_file": "prompt.md",
             "token_count_mode": "utf8_estimate", "context_window": 65536,
             "backend_presets": {"inkling-2-mini": {"temperature": 0.7}}}
    (tmp_path / "profiles.yaml").write_text(yaml.safe_dump({"profiles": {"local": main, "family": main, "model-test": trial}}))
    roles = grants()
    roles["harness-admin"].update(accounts_admin=True, profiles=["local", "family", "model-test"])
    (tmp_path / "identity.yaml").write_text(yaml.safe_dump({
        "mode": "oidc", "issuer": ISSUER, "client_id": CLIENT, "redirect_uri": REDIRECT, "provider_name": "Pocket ID",
        "roles_claim": "groups", "role_grants": roles,
        "service_key": {"profiles": ["local", "model-test"], "tools": [], "collections": []}}))
    monkeypatch.setenv("HARNESS_CHAT_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.setenv("HARNESS_TEST_ENDPOINT_HOSTS", "trial.test:8001, other.test")
    provider = Provider()
    calls = []

    def backend(request):
        calls.append((request.url.host, request.url.path, request.headers.get("authorization"),
                      json.loads(request.content) if request.content else None))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "inkling-2-mini"}]})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"count": 5})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "Hi"}, "finish_reason": "stop"}]})

    monkeypatch.setenv("GEN_API_KEY", "main-secret")
    app = create_app(tmp_path / "profiles.yaml", KEY, "http://backend/v1", httpx.MockTransport(backend),
                     identity_path=tmp_path / "identity.yaml", oidc_transport=httpx.MockTransport(provider.handler))
    return TestClient(app, base_url="http://harness.test"), provider, calls


def as_admin(client, provider):
    provider.claims = {"sub": "user-alice", "name": "Alice", "email": "alice@example.test", "groups": ["harness-admin"]}
    sign_in(client, provider)


def chat(client, model, headers=UI):
    return client.post("/v1/chat/completions", headers=headers, json={"model": model, "messages": [{"role": "user", "content": "Hello"}]})


def test_admin_saves_the_endpoint_and_the_key_never_comes_back(harness):
    client, provider, _ = harness
    with client:
        as_admin(client, provider)
        assert client.get("/v1/admin/test-endpoint", headers=UI).json() == {
            "configured": False, "profiles": ["model-test"], "allowed_hosts": ["other.test", "trial.test:8001"]}
        saved = client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT).json()
        assert saved["base_url"] == "http://trial.test:8001/v1" and saved["has_key"] is True
        assert "trial-secret" not in json.dumps(saved)
        # Leaving the key out keeps it; an empty key removes it.
        assert client.put("/v1/admin/test-endpoint", headers=UI, json={**ENDPOINT, "api_key": None}).json()["has_key"] is True
        assert client.put("/v1/admin/test-endpoint", headers=UI, json={**ENDPOINT, "api_key": ""}).json()["has_key"] is False
        assert client.delete("/v1/admin/test-endpoint", headers=UI).status_code == 204
        assert client.get("/v1/admin/test-endpoint", headers=UI).json()["configured"] is False


@pytest.mark.parametrize("url", ["ftp://trial.test/v1", "http://trial.test:8001", "http://user:pw@trial.test/v1", "http://trial.test/v1?x=1",
                                 # Hosts outside the operator's allowlist, including a different port and metadata/loopback.
                                 "http://trial.test:9000/v1", "http://169.254.169.254/v1", "http://127.0.0.1:8001/v1",
                                 "http://trial.test:notaport/v1"])
def test_bad_urls_are_refused(harness, url):
    client, provider, _ = harness
    with client:
        as_admin(client, provider)
        assert client.put("/v1/admin/test-endpoint", headers=UI, json={**ENDPOINT, "base_url": url}).status_code == 400


def test_only_a_signed_in_admin_may_set_it(harness):
    client, provider, _ = harness
    with client:
        assert client.get("/v1/admin/test-endpoint", headers={"Authorization": "Bearer " + KEY}).status_code == 403
        provider.claims = {"sub": "user-cole", "name": "Cole", "email": "cole@example.test", "groups": ["harness-family"]}
        sign_in(client, provider)
        assert client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT).status_code == 403


def test_test_profile_chats_through_the_saved_endpoint_with_its_own_key(harness):
    client, provider, calls = harness
    with client:
        as_admin(client, provider)
        assert chat(client, "model-test").status_code == 503  # nothing saved yet
        client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT)
        calls.clear()
        response = chat(client, "model-test")
        assert response.status_code == 200 and response.json()["choices"][0]["message"]["content"].startswith("Hi")
        host, path, auth, body = calls[-1]
        assert (host, path, auth) == ("trial.test", "/v1/chat/completions", "Bearer trial-secret")
        assert body["model"] == "inkling-2-mini" and body["temperature"] == 0.7
        assert response.headers["X-Harness-Context-Window"] == "32768"
        # Other profiles keep the main server and its key, and never call the trial server.
        calls.clear()
        assert chat(client, "local").status_code == 200
        assert all(c[0] == "backend" and c[2] == "Bearer main-secret" for c in calls)


def test_check_lists_the_served_models(harness):
    client, provider, calls = harness
    with client:
        as_admin(client, provider)
        client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT)
        result = client.post("/v1/admin/test-endpoint/check", headers=UI).json()
        assert result["ok"] is True and result["models"] == ["inkling-2-mini"]
        assert calls[-1][:3] == ("trial.test", "/v1/models", "Bearer trial-secret")
        client.put("/v1/admin/test-endpoint", headers=UI, json={**ENDPOINT, "model": "other"})
        assert client.post("/v1/admin/test-endpoint/check", headers=UI).json()["ok"] is False


def test_readiness_ignores_an_unset_test_endpoint(harness):
    client, _, _ = harness
    with client:
        assert client.get("/health/ready", headers={"Authorization": "Bearer " + KEY}).status_code in (200, 503)
        # The main catalog here serves only inkling-2-mini, so "actual-model" is reported missing, not the test profile.
        assert "test endpoint" not in client.get("/health/ready", headers={"Authorization": "Bearer " + KEY}).text


def test_tools_need_exact_counting_on_the_test_endpoint_too():
    base = {"backend_model": "x", "backend": "test", "system_prompt_file": "p.md", "client_tools": True}
    with pytest.raises(ValueError):
        Profile.model_validate({**base, "token_count_mode": "utf8_estimate"})
    for mode in ("llamacpp", "unsloth", "sglang", "vllm"):
        Profile.model_validate({**base, "token_count_mode": mode})


def test_images_stay_vllm_only():
    base = {"backend_model": "x", "backend": "test", "system_prompt_file": "p.md", "max_images": 1}
    with pytest.raises(ValueError):
        Profile.model_validate({**base, "token_count_mode": "sglang"})


def research_on_trial(tmp_path, monkeypatch, mode):
    """A research (tool loop) profile on the test endpoint; the endpoint row is written directly."""
    import sqlite3
    from test_app import setup
    from test_research import completion, tool
    monkeypatch.setenv("HARNESS_CHAT_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.setenv("HARNESS_TEST_ENDPOINT_HOSTS", "trial.test")
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "backup.md").write_text("# Backups\nRPO is 24 hours. This is synthetic data.")
    rounds = []

    def handler(request):
        if request.url.host != "trial.test":
            return None
        if request.url.path == "/v1/chat/count_tokens":
            return httpx.Response(200, json={"input_tokens": 40, "model": "inkling-2-mini"})
        if request.url.path == "/v1/tokenize":
            return httpx.Response(200, json={"tokens": [1] * 40, "count": 40, "max_model_len": 1048576})
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "<rendered>"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1, 2, 3, 4]})
        rounds.append(1)
        if len(rounds) == 1:
            return completion({"role": "assistant", "content": None, "tool_calls": [tool()]}, "tool_calls")
        return completion()
    client, calls = setup(tmp_path, {"backend": "test", "token_count_mode": mode, "research": {"notes_directory": "notes"},
                                     "backend_options": {"chat_template_kwargs": {"reasoning_effort": "low"}}}, handler=handler)
    with sqlite3.connect(tmp_path / "chat.sqlite3") as db:
        db.execute("""INSERT INTO test_endpoint VALUES (1,'http://trial.test/v1','',?,NULL,'[]','now')""", ("inkling-2-mini",))
    return client, calls


@pytest.mark.parametrize("stream", [False, True])
def test_tool_loop_counts_and_generates_on_the_unsloth_endpoint(tmp_path, monkeypatch, stream):
    from test_app import ask
    client, calls = research_on_trial(tmp_path, monkeypatch, "unsloth")
    with client:
        result = ask(client, stream=stream)
        assert result.status_code == 200 and "RPO is 24 hours" in result.text
    assert calls and all(c.url.host == "trial.test" for c in calls)
    counts = [json.loads(c.content) for c in calls if c.url.path == "/v1/chat/count_tokens"]
    assert len(counts) == 2 and counts[0]["tools"] and counts[0]["reasoning_effort"] == "low"
    assert counts[0]["model"] == "inkling-2-mini" and "chat_template_kwargs" not in counts[0]


@pytest.mark.parametrize("stream", [False, True])
def test_tool_loop_counts_with_sglang_tokenize(tmp_path, monkeypatch, stream):
    from test_app import ask
    client, calls = research_on_trial(tmp_path, monkeypatch, "sglang")
    with client:
        result = ask(client, stream=stream)
        assert result.status_code == 200 and "RPO is 24 hours" in result.text
    assert calls and all(c.url.host == "trial.test" for c in calls)
    counts = [json.loads(c.content) for c in calls if c.url.path == "/v1/tokenize"]
    assert len(counts) == 2 and counts[0]["tools"] and counts[0]["messages"]
    assert counts[0]["model"] == "inkling-2-mini" and counts[0]["chat_template_kwargs"] == {"reasoning_effort": "low"}
    # SGLang refuses add_generation_prompt for non-Jinja templates; the count matches without it.
    assert "add_generation_prompt" not in counts[0]


def test_llamacpp_mode_renders_then_tokenizes(tmp_path, monkeypatch):
    from test_app import ask
    client, calls = research_on_trial(tmp_path, monkeypatch, "llamacpp")
    with client:
        assert ask(client).status_code == 200
    paths = [c.url.path for c in calls]
    assert paths[:3] == ["/apply-template", "/tokenize", "/v1/chat/completions"]
    rendered = json.loads(calls[0].content)
    assert rendered["tools"] and rendered["chat_template_kwargs"] == {"reasoning_effort": "low"} and "model" not in rendered
    assert json.loads(calls[1].content) == {"content": "<rendered>", "add_special": True, "parse_special": True}
    assert all(c.url.host == "trial.test" for c in calls)


def test_unset_allowlist_turns_the_feature_off(harness, monkeypatch):
    client, provider, _ = harness
    with client:
        as_admin(client, provider)
        monkeypatch.delenv("HARNESS_TEST_ENDPOINT_HOSTS")
        response = client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT)
        assert response.status_code == 503 and "HARNESS_TEST_ENDPOINT_HOSTS" in response.text


def test_removing_a_host_from_the_allowlist_stops_chats_at_once(harness, monkeypatch):
    client, provider, calls = harness
    with client:
        as_admin(client, provider)
        client.put("/v1/admin/test-endpoint", headers=UI, json=ENDPOINT)
        monkeypatch.setenv("HARNESS_TEST_ENDPOINT_HOSTS", "other.test")
        calls.clear()
        assert chat(client, "model-test").status_code == 503
        assert not [c for c in calls if c[0] == "trial.test"]
        # The admin still sees the saved endpoint to change it.
        assert client.get("/v1/admin/test-endpoint", headers=UI).json()["base_url"] == "http://trial.test:8001/v1"
