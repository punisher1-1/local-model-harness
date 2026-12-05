"""A second, admin-set model endpoint for trying a model the main vLLM server can't run yet.

An admin with the accounts_admin grant enters an OpenAI-compatible base URL (Unsloth,
llama.cpp, LM Studio, a hosted API), an optional API key and a model ID in Settings >
Test model. Profiles that set `backend: test` chat through it; every other profile keeps
using GEN_URL. The endpoint is stored in the harness's SQLite file (HARNESS_CHAT_DB), and
the key is never sent back to the browser.

The operator lists the hosts an admin may choose in HARNESS_TEST_ENDPOINT_HOSTS (.env), so
an admin account alone can't send chats to an arbitrary server. Unset, the feature is off.

Tool profiles need exact token counting from the test server too: token_count_mode
llamacpp (a llama.cpp server), unsloth (Unsloth Studio) or sglang (an SGLang server);
see compaction.count_tokens.
Everything a test profile sends, tool results included, goes to that server.
"""
import json
import os
import sqlite3
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

SCHEMA = """CREATE TABLE IF NOT EXISTS test_endpoint (id INTEGER PRIMARY KEY CHECK (id = 1),
    base_url TEXT NOT NULL, api_key TEXT NOT NULL, model TEXT NOT NULL, context_window INTEGER,
    updated_by TEXT NOT NULL, updated_at TEXT NOT NULL)"""
MAX_BODY = 8192


class EndpointForm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=256)
    # None keeps the saved key; "" removes it.
    api_key: str | None = Field(default=None, max_length=1000)
    context_window: int | None = Field(default=None, ge=1024, le=2_000_000)


@contextmanager
def database(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def allowed_hosts():
    """Operator allowlist: comma-separated `host` (any port) or `host:port` entries."""
    return frozenset(h.strip().lower() for h in os.getenv("HARNESS_TEST_ENDPOINT_HOSTS", "").split(",") if h.strip())


def host_allowed(url, allowed):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return bool(host) and (host in allowed or f"{host}:{port}" in allowed)


def clean_url(url):
    url = url.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        parsed.port
    except ValueError:
        parsed = None
    if (parsed is None or parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not parsed.path.endswith("/v1")):
        raise HTTPException(400, "Enter an http(s) base URL ending in /v1, without a user name, password or query "
                                 "(for example http://gpu-node:8001/v1)")
    allowed = allowed_hosts()
    if not host_allowed(url, allowed):
        raise HTTPException(400, f"{parsed.hostname} isn't an allowed test host; allowed: {', '.join(sorted(allowed))}")
    return url


def load(app, enforce=True):
    path = app.state.test_endpoint_db
    if not path:
        return None
    with database(path) as db:
        row = db.execute("SELECT * FROM test_endpoint WHERE id=1").fetchone()
    # Re-checked on every use, so removing a host from the allowlist stops it at once.
    if enforce and row is not None and not host_allowed(row["base_url"], allowed_hosts()):
        raise HTTPException(503, "The saved test endpoint's host is no longer in HARNESS_TEST_ENDPOINT_HOSTS; an admin must change it")
    return row


def client_for(app, row):
    """One client per saved URL and key, reused across requests and closed at shutdown.

    A client of its own, so neither key is ever sent to the other server. A replaced
    endpoint's client stays open until shutdown, so requests already using it finish.
    """
    cache_key = (row["base_url"], row["api_key"])
    client = app.state.trial_clients.get(cache_key)
    if client is None:
        headers = {"Authorization": f"Bearer {row['api_key']}"} if row["api_key"] else {}
        client = httpx.AsyncClient(headers=headers, timeout=app.state.settings.request_timeout_seconds,
                                   transport=app.state.transport, trust_env=False, follow_redirects=False)
        app.state.trial_clients[cache_key] = client
    return client


def resolve_test_profile(app, profile):
    """The profile with the saved model and window, and the saved endpoint row."""
    row = load(app)
    if row is None:
        raise HTTPException(503, "This profile uses the test endpoint, and none is set; an admin sets it in Settings > Test model")
    config = profile.model_dump()
    preset = profile.backend_presets.get(row["model"])
    if preset:
        config.update({k: v for k, v in preset.model_dump(exclude_unset=True).items()
                       if k != "context_window" or v is not None})
    config["backend_model"] = row["model"]
    if row["context_window"]:
        config["context_window"] = min(config["context_window"], row["context_window"])
    try:
        resolved = type(profile).model_validate(config)
    except ValueError:
        raise HTTPException(503, "The test endpoint's context window is too small for this profile's output budget") from None
    return resolved, row


def install_test_endpoint(app, auth):
    path = os.getenv("HARNESS_CHAT_DB") or None
    app.state.test_endpoint_db = path
    if path:
        with database(path) as db:
            db.execute(SCHEMA)

    def response(data, status=200):
        return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})

    def admin(request, action):
        p = request.state.principal
        p.ensure_current()
        allowed = p.kind == "jwt_subject" and p.accounts_admin
        app.state.identity.audit(p, action, "test_endpoint", allowed)
        if not allowed:
            raise HTTPException(403, "Setting the test endpoint needs the accounts_admin grant")
        if not path:
            raise HTTPException(503, "Harness storage (HARNESS_CHAT_DB) is not configured")
        if not allowed_hosts():
            raise HTTPException(503, "Test endpoints are off: the operator sets HARNESS_TEST_ENDPOINT_HOSTS in .env to allow them")
        return p

    def public(row):
        profiles = sorted(n for n, p in app.state.settings.profiles.items() if p.backend == "test")
        if row is None:
            return {"configured": False, "profiles": profiles, "allowed_hosts": sorted(allowed_hosts())}
        return {"configured": True, "base_url": row["base_url"], "model": row["model"], "has_key": bool(row["api_key"]),
                "context_window": row["context_window"], "updated_at": row["updated_at"],
                "profiles": profiles, "allowed_hosts": sorted(allowed_hosts())}

    @app.get("/v1/admin/test-endpoint", dependencies=[Depends(auth)])
    def read(request: Request):
        admin(request, "test_endpoint.read")
        return response(public(load(app, enforce=False)))

    @app.put("/v1/admin/test-endpoint", dependencies=[Depends(auth)])
    async def save(request: Request):
        p = admin(request, "test_endpoint.save")
        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(413, "Request is too large")
        try:
            form = EndpointForm.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "Send a base URL, a model ID, an optional API key and an optional context window "
                                     "(1,024 tokens or more)") from None
        url, model = clean_url(form.base_url), form.model.strip()
        if not model:
            raise HTTPException(400, "Enter the model ID the server serves")
        current = load(app, enforce=False)
        key = (current["api_key"] if current else "") if form.api_key is None else form.api_key.strip()
        with database(path) as db:
            db.execute("""INSERT INTO test_endpoint (id,base_url,api_key,model,context_window,updated_by,updated_at)
                VALUES (1,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url, api_key=excluded.api_key, model=excluded.model,
                context_window=excluded.context_window, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
                       (url, key, model, form.context_window, json.dumps([p.kind, p.actor_id])))
        return response(public(load(app, enforce=False)))

    @app.delete("/v1/admin/test-endpoint", dependencies=[Depends(auth)])
    def clear(request: Request):
        admin(request, "test_endpoint.delete")
        with database(path) as db:
            db.execute("DELETE FROM test_endpoint WHERE id=1")
        return Response(status_code=204)

    @app.post("/v1/admin/test-endpoint/check", dependencies=[Depends(auth)])
    async def check(request: Request):
        """Lists the models the saved endpoint serves, so the admin can confirm the URL, key and ID."""
        admin(request, "test_endpoint.check")
        row = load(app)
        if row is None:
            raise HTTPException(404, "No test endpoint is saved")
        try:
            result = await client_for(app, row).get(row["base_url"] + "/models", timeout=10)
        except httpx.HTTPError:
            return response({"ok": False, "message": "Could not reach the server; check the URL and that it is running"})
        if result.status_code in (401, 403):
            return response({"ok": False, "message": f"The server refused the API key (HTTP {result.status_code})"})
        try:
            result.raise_for_status()
            if len(result.content) > 262144:
                raise ValueError
            ids = [m["id"] for m in result.json()["data"] if isinstance(m.get("id"), str)][:64]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return response({"ok": False, "message": f"The server answered, but not with an OpenAI model list (HTTP {result.status_code})"})
        found = row["model"] in ids
        return response({"ok": found, "models": ids,
                         "message": "Connected; the model is served" if found else
                         f"Connected, but the server doesn't list {row['model']}; pick one of its models"})
