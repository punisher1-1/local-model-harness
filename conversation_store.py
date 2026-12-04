"""Private UI transcripts and the projects that group them. Separate from recalled memories and model policy."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from images import MAX_IMAGES_PER_MESSAGE, check_data_url

# Room for a few attached documents (each up to 1,000,000 characters of text).
MAX_BYTES = 16_000_000


class Run(BaseModel):
    """One python_run behind an answer, as the sandbox returned it (Python runs panel)."""
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(max_length=20_000)
    stdout: str | None = Field(default=None, max_length=16_000)
    stderr: str | None = Field(default=None, max_length=16_000)
    exit_code: int | None = None
    timed_out: bool | None = None
    output_limit: bool | None = None
    truncated: bool | None = None
    error: str | None = Field(default=None, max_length=200)


class Attachment(BaseModel):
    """A document attached to a user message, as converted text (documents.py). Saved with
    the chat so later turns replay it; the original file is never stored."""
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=1_000_000)
    chars: int = Field(ge=0)
    tokens: int | None = Field(default=None, ge=0)
    digest: bool = False


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=128)
    role: Literal["user", "assistant"]
    content: str = Field(max_length=500_000)
    skill: str = Field(default="", max_length=128)
    status: Literal["complete", "stopped", "failed"] = "complete"
    error: str | None = Field(default=None, max_length=1000)
    finish: str | None = Field(default=None, max_length=64)
    runs: list[Run] | None = Field(default=None, max_length=16)
    attachments: list[Attachment] | None = Field(default=None, max_length=5)
    # Pictures on a user message, as the data URLs that were sent (the chat UI shrinks them first).
    images: list[Annotated[str, AfterValidator(check_data_url)]] | None = Field(default=None, max_length=MAX_IMAGES_PER_MESSAGE)


class Conversation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=160)
    revision: int = Field(ge=0)
    messages: list[Message] = Field(max_length=4096)
    # Per-chat UI choices. They are display state only; the chat request still
    # carries the selection and the server revalidates it every time.
    skill: str = Field(default="", max_length=128)
    mcp_servers: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(default=None, max_length=8)
    project_id: UUID | None = None


class ConversationAppend(BaseModel):
    """New messages for the end of a saved chat, plus its current options. The chat UI sends
    this each turn instead of the whole transcript, so attached documents upload once."""
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)
    messages: list[Message] = Field(max_length=4096)
    skill: str = Field(default="", max_length=128)
    mcp_servers: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(default=None, max_length=8)
    project_id: UUID | None = None


MAX_MESSAGES = 4096
TOO_LARGE = f"Conversation exceeds the {MAX_BYTES // 1_000_000} MB storage limit; start a new chat"


class Project(BaseModel):
    """A folder of chats with the defaults a new chat in it starts from. Defaults are
    display state like a chat's options: every request is still checked by the server."""
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=80)
    profile: str = Field(min_length=1, max_length=128)
    skill: str = Field(default="", max_length=128)
    mcp_servers: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=8)


class BulkDelete(BaseModel):
    """Saved chats to delete at once (the sidebar's Select mode)."""
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[UUID] = Field(min_length=1, max_length=1000)


class Preferences(BaseModel):
    """Per-person display choices. Hiding a profile only removes it from this person's
    pickers; it is not a permission and leaves profiles.yaml and other people untouched."""
    model_config = ConfigDict(extra="forbid", strict=True)
    hidden_profiles: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=256)


MAX_PROJECTS = 100
MAX_USER_SKILLS = 50
USER_SKILL_CHARS = 16000


class UserSkill(BaseModel):
    """A Markdown workflow the user writes or imports. It is applied as user-authored
    instructions for one request at a time and never grants tools or permissions."""
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=USER_SKILL_CHARS)
    # Identity groups (role_grants names) whose members may use it, read-only. Empty: private.
    shared_groups: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=8)
    # Profiles whose Workflow menu and quick buttons offer it. Empty: every profile. This is a
    # display choice, not a permission: the chat route does not refuse a skill by profile.
    profiles: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=64)


def skill_summary(content):
    """The first sentence of a skill's first paragraph (headings skipped), for pickers."""
    for line in content.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            first = line.split(". ")[0].rstrip(".")
            return (first if len(first) <= 160 else first[:157] + "…") + "."
    return ""


@contextmanager
def database(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def install_conversations(app, auth):
    path = os.getenv("HARNESS_CHAT_DB")
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with database(path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS conversations (owner TEXT NOT NULL, id TEXT NOT NULL, profile TEXT NOT NULL, title TEXT NOT NULL, revision INTEGER NOT NULL, messages TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(owner,id))")
            if "options" not in {row["name"] for row in db.execute("PRAGMA table_info(conversations)")}:
                db.execute("ALTER TABLE conversations ADD COLUMN options TEXT NOT NULL DEFAULT '{}'")
            db.execute("CREATE TABLE IF NOT EXISTS accounts (actor_id TEXT PRIMARY KEY, issuer TEXT NOT NULL, subject TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL, groups TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS user_skills (owner TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, content TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(owner,id))")
            if "shared_groups" not in {row["name"] for row in db.execute("PRAGMA table_info(user_skills)")}:
                db.execute("ALTER TABLE user_skills ADD COLUMN shared_groups TEXT NOT NULL DEFAULT '[]'")
            if "profiles" not in {row["name"] for row in db.execute("PRAGMA table_info(user_skills)")}:
                db.execute("ALTER TABLE user_skills ADD COLUMN profiles TEXT NOT NULL DEFAULT '[]'")
            db.execute("CREATE TABLE IF NOT EXISTS preferences (owner TEXT PRIMARY KEY, hidden_profiles TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS projects (owner TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, profile TEXT NOT NULL, skill TEXT NOT NULL, mcp_servers TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(owner,id))")
        os.chmod(path, 0o600)

    def identity(request):
        p = request.state.principal
        p.ensure_current()
        if not path:
            raise HTTPException(503, "Chat history storage is not configured")
        return p, json.dumps([p.kind, p.actor_id])

    def allowed_row(db, owner, cid, principal):
        row = db.execute("SELECT * FROM conversations WHERE owner=? AND id=?", (owner,str(cid))).fetchone()
        if row is None or not principal.can_profile(row["profile"]):
            raise HTTPException(404, "Conversation not found")
        return row

    def response(data):
        return JSONResponse(data, headers={"Cache-Control":"no-store"})

    async def bounded_body(request, limit=MAX_BYTES, message=TOO_LARGE):
        # Stop reading as soon as the body passes the limit, so an oversized upload is never held whole.
        if int(request.headers.get("content-length") or 0) > limit:
            raise HTTPException(413, message)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>limit:
                raise HTTPException(413, message)
        return body

    def existing_project(db, owner, project_id):
        # A project deleted in another tab leaves the chat ungrouped rather than failing the save.
        return str(project_id) if project_id and db.execute(
            "SELECT 1 FROM projects WHERE owner=? AND id=?", (owner,str(project_id))).fetchone() else None

    @app.get("/v1/conversations", dependencies=[Depends(auth)])
    def listing(request: Request, offset: int = 0):
        p, owner = identity(request)
        if offset < 0:
            raise HTTPException(400, "Invalid offset")
        with database(path) as db:
            rows = db.execute("SELECT id,profile,title,revision,updated_at,options FROM conversations WHERE owner=? ORDER BY updated_at DESC,id", (owner,)).fetchall()
        rows = [dict(row) for row in rows if p.can_profile(row["profile"])]
        for row in rows:
            row["project_id"] = json.loads(row.pop("options") or "{}").get("project_id")
        return response({"data":rows[offset:offset+100], "next_offset":offset+100 if len(rows)>offset+100 else None})

    @app.get("/v1/conversations/{cid}", dependencies=[Depends(auth)])
    def read(cid: UUID, request: Request):
        p, owner = identity(request)
        with database(path) as db:
            row = dict(allowed_row(db,owner,cid,p))
        row.pop("owner")
        row["messages"] = json.loads(row["messages"])
        options = json.loads(row.pop("options") or "{}")
        row["skill"] = options.get("skill", "")
        row["mcp_servers"] = options.get("mcp_servers")
        row["project_id"] = options.get("project_id")
        return response(row)

    @app.put("/v1/conversations/{cid}", dependencies=[Depends(auth)])
    async def save(cid: UUID, request: Request):
        p, owner = identity(request)
        body = await bounded_body(request)
        try:
            item = Conversation.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "Invalid conversation") from None
        p.require_profile(item.profile)
        if item.profile not in app.state.settings.profiles:
            raise HTTPException(400, "Unknown profile")
        def commit():
            # A short transaction serializes the revision check and write across workers.
            with database(path) as db:
                db.execute("BEGIN IMMEDIATE")
                old = db.execute("SELECT profile,revision FROM conversations WHERE owner=? AND id=?", (owner,str(cid))).fetchone()
                if old and old["profile"] != item.profile:
                    raise HTTPException(409, "A conversation cannot change profiles")
                if item.revision != (old["revision"] if old else 0):
                    raise HTTPException(409, "This chat changed in another tab. Reopen it before continuing")
                if not old and db.execute("SELECT count(*) FROM conversations WHERE owner=?", (owner,)).fetchone()[0]>=1000:
                    raise HTTPException(409, "Chat history limit reached; delete an old conversation first")
                revision = item.revision+1
                options = json.dumps({"skill": item.skill, "mcp_servers": item.mcp_servers, "project_id": existing_project(db, owner, item.project_id)})
                db.execute("INSERT INTO conversations (owner,id,profile,title,revision,messages,updated_at,options) VALUES (?,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),?) ON CONFLICT(owner,id) DO UPDATE SET title=excluded.title, revision=excluded.revision, messages=excluded.messages, updated_at=excluded.updated_at, options=excluded.options", (owner,str(cid),item.profile,item.title,revision,json.dumps([m.model_dump() for m in item.messages]),options))
            return revision
        revision = await run_in_threadpool(commit)
        return response({"id":str(cid),"revision":revision})

    @app.patch("/v1/conversations/{cid}", dependencies=[Depends(auth)])
    async def append(cid: UUID, request: Request):
        """Add messages to the end of a saved chat and update its options. Same revision
        check and limits as a full save; earlier messages are never changed."""
        p, owner = identity(request)
        try:
            item = ConversationAppend.model_validate_json(await bounded_body(request))
        except ValidationError:
            raise HTTPException(400, "Invalid conversation") from None
        def commit():
            with database(path) as db:
                db.execute("BEGIN IMMEDIATE")
                old = allowed_row(db, owner, cid, p)
                if item.revision != old["revision"]:
                    raise HTTPException(409, "This chat changed in another tab. Reopen it before continuing")
                messages = json.loads(old["messages"]) + [m.model_dump() for m in item.messages]
                if len(messages) > MAX_MESSAGES:
                    raise HTTPException(400, "Invalid conversation")
                stored = json.dumps(messages)
                if len(stored.encode()) > MAX_BYTES:
                    raise HTTPException(413, TOO_LARGE)
                options = json.dumps({"skill": item.skill, "mcp_servers": item.mcp_servers, "project_id": existing_project(db, owner, item.project_id)})
                db.execute("UPDATE conversations SET revision=?, messages=?, options=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE owner=? AND id=?",
                           (item.revision+1, stored, options, owner, str(cid)))
            return item.revision+1
        revision = await run_in_threadpool(commit)
        return response({"id":str(cid),"revision":revision})

    @app.delete("/v1/conversations/{cid}", dependencies=[Depends(auth)])
    def delete(cid: UUID, revision: int, request: Request):
        p, owner = identity(request)
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = allowed_row(db,owner,cid,p)
            if row["revision"] != revision:
                raise HTTPException(409, "This chat changed in another tab. Reopen it before deleting")
            db.execute("DELETE FROM conversations WHERE owner=? AND id=?", (owner,str(cid)))
        return Response(status_code=204)

    @app.post("/v1/conversations/delete", dependencies=[Depends(auth)])
    async def delete_many(request: Request):
        """Delete several saved chats at once. Chats this identity cannot see (another
        owner, or a profile it is not granted) are skipped, as if they did not exist."""
        p, owner = identity(request)
        body = await bounded_body(request, 65536, "Too many chats in one request")
        try:
            item = BulkDelete.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "Invalid chat list") from None
        ids = sorted({str(cid) for cid in item.ids})
        def commit():
            with database(path) as db:
                db.execute("BEGIN IMMEDIATE")
                marks = ",".join("?" * len(ids))
                rows = db.execute(f"SELECT id,profile FROM conversations WHERE owner=? AND id IN ({marks})", (owner, *ids)).fetchall()
                gone = [r["id"] for r in rows if p.can_profile(r["profile"])]
                if gone:
                    db.execute(f"DELETE FROM conversations WHERE owner=? AND id IN ({','.join('?' * len(gone))})", (owner, *gone))
            return gone
        return response({"deleted": await run_in_threadpool(commit)})

    def visible_hidden(p, hidden):
        # Profiles removed from profiles.yaml or no longer granted drop out of the list.
        return [name for name in hidden if name in app.state.settings.profiles and p.can_profile(name)]

    @app.get("/v1/preferences", dependencies=[Depends(auth)])
    def preferences(request: Request):
        p, owner = identity(request)
        with database(path) as db:
            row = db.execute("SELECT hidden_profiles FROM preferences WHERE owner=?", (owner,)).fetchone()
        return response({"hidden_profiles": visible_hidden(p, json.loads(row["hidden_profiles"]) if row else [])})

    @app.put("/v1/preferences", dependencies=[Depends(auth)])
    async def save_preferences(request: Request):
        p, owner = identity(request)
        body = await bounded_body(request, 65536, "Preferences are too large")
        try:
            item = Preferences.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "Invalid preferences") from None
        hidden = list(dict.fromkeys(item.hidden_profiles))
        if any(name not in app.state.settings.profiles or not p.can_profile(name) for name in hidden):
            raise HTTPException(400, "Unknown profile")
        if not any(p.can_profile(name) and name not in hidden for name in app.state.settings.profiles):
            raise HTTPException(409, "Keep at least one profile visible")
        with database(path) as db:
            db.execute("INSERT INTO preferences (owner,hidden_profiles,updated_at) VALUES (?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                       "ON CONFLICT(owner) DO UPDATE SET hidden_profiles=excluded.hidden_profiles, updated_at=excluded.updated_at",
                       (owner, json.dumps(hidden)))
        return response({"hidden_profiles": hidden})

    def project_row(row):
        return {"id": row["id"], "name": row["name"], "profile": row["profile"], "skill": row["skill"],
                "mcp_servers": json.loads(row["mcp_servers"]), "updated_at": row["updated_at"]}

    @app.get("/v1/projects", dependencies=[Depends(auth)])
    def projects(request: Request):
        p, owner = identity(request)
        with database(path) as db:
            rows = db.execute("SELECT * FROM projects WHERE owner=? ORDER BY name COLLATE NOCASE,id", (owner,)).fetchall()
        return response({"data": [project_row(r) for r in rows if p.can_profile(r["profile"])]})

    @app.put("/v1/projects/{pid}", dependencies=[Depends(auth)])
    async def save_project(pid: UUID, request: Request):
        p, owner = identity(request)
        body = await request.body()
        if len(body) > 16384:
            raise HTTPException(413, "Project is too large")
        try:
            item = Project.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "Invalid project") from None
        p.require_profile(item.profile)
        if item.profile not in app.state.settings.profiles:
            raise HTTPException(400, "Unknown profile")
        if len(set(item.mcp_servers)) != len(item.mcp_servers):
            raise HTTPException(400, "A tool server is listed more than once")
        def commit():
            with database(path) as db:
                db.execute("BEGIN IMMEDIATE")
                exists = db.execute("SELECT 1 FROM projects WHERE owner=? AND id=?", (owner,str(pid))).fetchone()
                if not exists and db.execute("SELECT count(*) FROM projects WHERE owner=?", (owner,)).fetchone()[0] >= MAX_PROJECTS:
                    raise HTTPException(409, f"Project limit reached ({MAX_PROJECTS}); delete one first")
                db.execute("INSERT INTO projects (owner,id,name,profile,skill,mcp_servers,updated_at) VALUES (?,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) ON CONFLICT(owner,id) DO UPDATE SET name=excluded.name, profile=excluded.profile, skill=excluded.skill, mcp_servers=excluded.mcp_servers, updated_at=excluded.updated_at",
                           (owner,str(pid),item.name.strip() or item.name,item.profile,item.skill,json.dumps(item.mcp_servers)))
                return project_row(db.execute("SELECT * FROM projects WHERE owner=? AND id=?", (owner,str(pid))).fetchone())
        return response(await run_in_threadpool(commit))

    @app.delete("/v1/projects/{pid}", dependencies=[Depends(auth)])
    def delete_project(pid: UUID, request: Request):
        """Remove the folder only. Its chats stay saved and return to the ungrouped list."""
        p, owner = identity(request)
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM projects WHERE owner=? AND id=?", (owner,str(pid))).fetchone():
                raise HTTPException(404, "Project not found")
            db.execute("DELETE FROM projects WHERE owner=? AND id=?", (owner,str(pid)))
            db.execute("UPDATE conversations SET options=json_set(options,'$.project_id',NULL) WHERE owner=? AND json_extract(options,'$.project_id')=?", (owner,str(pid)))
        return Response(status_code=204)

    def skill_row(row, content=False):
        data = {"id": row["id"], "name": row["name"], "summary": skill_summary(row["content"]), "updated_at": row["updated_at"],
                "profiles": json.loads(row["profiles"])}
        if "shared_by" in row.keys():
            data.update(shared=True, shared_by=row["shared_by"] or "another account")
        else:
            data["shared_groups"] = json.loads(row["shared_groups"])
        if content:
            data["content"] = row["content"]
        return data

    # Other accounts' skills shared with one of this identity's groups, named by their owner.
    # The groups come from the signed-in session, so leaving a group in Pocket ID removes
    # access at the next sign-in. A skill with the same ID as one of your own is hidden.
    SHARED = """SELECT s.*, COALESCE(NULLIF(a.name,''), NULLIF(a.email,'')) AS shared_by FROM user_skills s
        LEFT JOIN accounts a ON json_extract(s.owner,'$[0]')='jwt_subject' AND a.actor_id=json_extract(s.owner,'$[1]')
        WHERE s.owner<>? AND EXISTS (SELECT 1 FROM json_each(s.shared_groups) g WHERE g.value IN (SELECT value FROM json_each(?)))
          AND NOT EXISTS (SELECT 1 FROM user_skills o WHERE o.owner=? AND o.id=s.id)"""

    def shared_rows(db, p, owner, sid=None):
        query = SHARED + (" AND s.id=?" if sid else "") + " ORDER BY s.name COLLATE NOCASE, s.id"
        return db.execute(query, (owner, json.dumps(sorted(p.groups)), owner, *([sid] if sid else []))).fetchall()

    def share_options(request):
        config = getattr(getattr(request.app.state, "identity", None), "config", None)
        return sorted(getattr(config, "role_grants", None) or {})

    @app.get("/v1/skills", dependencies=[Depends(auth)])
    def user_skills(request: Request):
        p, owner = identity(request)
        with database(path) as db:
            rows = db.execute("SELECT * FROM user_skills WHERE owner=? ORDER BY name COLLATE NOCASE,id", (owner,)).fetchall()
            shared = shared_rows(db, p, owner)
        groups = share_options(request) if p.kind == "jwt_subject" else []
        return response({"data": [skill_row(r) for r in rows] + [skill_row(r) for r in shared], "share_groups": groups})

    @app.get("/v1/skills/{sid}", dependencies=[Depends(auth)])
    def read_skill(sid: UUID, request: Request):
        p, owner = identity(request)
        with database(path) as db:
            row = db.execute("SELECT * FROM user_skills WHERE owner=? AND id=?", (owner, str(sid))).fetchone()
            row = row or next(iter(shared_rows(db, p, owner, str(sid))), None)
        if row is None:
            raise HTTPException(404, "Skill not found")
        return response(skill_row(row, content=True))

    @app.put("/v1/skills/{sid}", dependencies=[Depends(auth)])
    async def save_skill(sid: UUID, request: Request):
        p, owner = identity(request)
        body = await request.body()
        if len(body) > USER_SKILL_CHARS * 4 + 1024:
            raise HTTPException(413, f"Skill is too large; keep it under {USER_SKILL_CHARS:,} characters")
        try:
            item = UserSkill.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, f"Invalid skill: it needs a name (up to 80 characters) and content (up to {USER_SKILL_CHARS:,} characters)") from None
        if not item.name.strip() or not item.content.strip():
            raise HTTPException(400, "A skill needs a name and some content")
        if item.shared_groups:
            unknown = set(item.shared_groups) - set(share_options(request))
            if p.kind != "jwt_subject":
                raise HTTPException(400, "Sign in with your account to share skills")
            if unknown:
                raise HTTPException(400, "Unknown group: " + ", ".join(sorted(unknown)))
        unknown = set(item.profiles) - set(app.state.settings.profiles)
        if unknown:
            raise HTTPException(400, "Unknown profile: " + ", ".join(sorted(unknown)))
        groups = json.dumps(sorted(set(item.shared_groups)))
        profiles = json.dumps(sorted(set(item.profiles)))
        def commit():
            with database(path) as db:
                db.execute("BEGIN IMMEDIATE")
                # IDs are unique across accounts, so a shared skill's ID always names one skill.
                if db.execute("SELECT 1 FROM user_skills WHERE id=? AND owner<>?", (str(sid), owner)).fetchone():
                    raise HTTPException(409, "That skill ID belongs to another account; save it as a new skill")
                exists = db.execute("SELECT 1 FROM user_skills WHERE owner=? AND id=?", (owner, str(sid))).fetchone()
                if not exists and db.execute("SELECT count(*) FROM user_skills WHERE owner=?", (owner,)).fetchone()[0] >= MAX_USER_SKILLS:
                    raise HTTPException(409, f"Skill limit reached ({MAX_USER_SKILLS}); delete one first")
                db.execute("INSERT INTO user_skills (owner,id,name,content,shared_groups,profiles,updated_at) VALUES (?,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) ON CONFLICT(owner,id) DO UPDATE SET name=excluded.name, content=excluded.content, shared_groups=excluded.shared_groups, profiles=excluded.profiles, updated_at=excluded.updated_at",
                           (owner, str(sid), item.name.strip(), item.content.strip(), groups, profiles))
                return skill_row(db.execute("SELECT * FROM user_skills WHERE owner=? AND id=?", (owner, str(sid))).fetchone(), content=True)
        return response(await run_in_threadpool(commit))

    @app.delete("/v1/skills/{sid}", dependencies=[Depends(auth)])
    def delete_skill(sid: UUID, request: Request):
        """Chats and projects that chose it fall back to Automatic in the UI."""
        p, owner = identity(request)
        with database(path) as db:
            if db.execute("DELETE FROM user_skills WHERE owner=? AND id=?", (owner, str(sid))).rowcount == 0:
                raise HTTPException(404, "Skill not found")
        return Response(status_code=204)

    def load_user_skill(principal, value):
        """The named skill of this identity, or one shared with its groups, for the chat route:
        (name, content, shared_by or None). Raises a 400 the user can act on."""
        try:
            sid = str(UUID(value.strip()))
        except (ValueError, AttributeError):
            raise HTTPException(400, "Invalid X-Harness-User-Skill; expected a skill ID") from None
        if not path:
            raise HTTPException(400, "Your skills need chat history storage, which is not configured")
        principal.ensure_current()
        owner = json.dumps([principal.kind, principal.actor_id])
        with database(path) as db:
            row = db.execute("SELECT name,content FROM user_skills WHERE owner=? AND id=?", (owner, sid)).fetchone()
            if row is not None:
                return row["name"], row["content"], None
            row = next(iter(shared_rows(db, principal, owner, sid)), None)
        if row is None:
            raise HTTPException(400, "That skill no longer exists or is no longer shared with you. Choose another workflow for this chat.")
        return row["name"], row["content"], row["shared_by"] or "another account"

    app.state.load_user_skill = load_user_skill

    async def record_account(principal, issuer, subject, user):
        """Remember who has signed in, so scripts/claim_shared_data.py can name a target account."""
        if not path:
            return
        def write():
            with database(path) as db:
                db.execute("INSERT INTO accounts (actor_id,issuer,subject,name,email,groups,first_seen,last_seen) VALUES (?,?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                           "ON CONFLICT(actor_id) DO UPDATE SET name=excluded.name, email=excluded.email, groups=excluded.groups, last_seen=excluded.last_seen",
                           (principal.actor_id, issuer, subject, user["name"], user["email"], json.dumps(user["groups"])))
        await run_in_threadpool(write)

    app.state.record_account = record_account

    @app.get("/v1/admin/accounts", dependencies=[Depends(auth)])
    def accounts(request: Request):
        """Everyone who has signed in, and whether they have a browser session now. Sessions
        live in process memory, so a restart shows everyone as signed out."""
        p = request.state.principal
        p.ensure_current()
        app.state.identity.audit(p, "accounts.list", "accounts", p.accounts_admin)
        if not p.accounts_admin:
            raise HTTPException(403, "Account list access denied")
        if not path:
            raise HTTPException(503, "Chat history storage is not configured")
        with database(path) as db:
            rows = db.execute("SELECT actor_id,name,email,groups,first_seen,last_seen FROM accounts ORDER BY last_seen DESC").fetchall()
        live = app.state.sessions.by_actor()
        grants = app.state.identity.config.role_grants
        data = []
        for row in rows:
            count, last = live.get(row["actor_id"], (0, None))
            groups = json.loads(row["groups"])
            data.append({"name": row["name"], "email": row["email"], "groups": groups,
                         # Group membership as of the last sign-in; a removed group still shows until then.
                         "has_access": any(g in grants and grants[g].profiles for g in groups), "first_seen": row["first_seen"],
                         "last_sign_in": row["last_seen"], "sessions": count,
                         "last_active": int(last) if last else None, "you": row["actor_id"] == p.actor_id})
        # Signed in first, most recently active first; then by last sign-in (the query order).
        data.sort(key=lambda r: -(r["last_active"] or 0))
        keys, last = live.get("service_key", (0, None))
        return response({"data": data, "key_sessions": keys, "key_last_active": int(last) if last else None,
                         "idle_timeout_seconds": int(app.state.sessions.idle)})
