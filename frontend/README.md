# Harness chat client

A small React client served by the harness at `/chat/`. Its layout comes from the earlier ai-frontend Electron app (top banner, sidebar with recent chats, chat bubbles with avatars, Settings modal), rebranded as Local Model Harness with a text logo placeholder (`src/components/Brand.jsx`). The original project is unchanged. Its RAG server, Electron integration, original logos, feedback link, and document upload are not included.

Code layout: `src/App.jsx` owns sign-in state, projects, conversations and streaming; `src/components/` holds `Login`, `Sidebar`, `ChatArea`, `MessageBubble`, `ChatInput`, `SettingsModal`, `SkillsPanel`, `WorkflowSelect`, `ProjectModal` and `Brand`, each with a stylesheet in `src/styles/`. Colour tokens live in `src/base.css`; inline style attributes are avoided because the shell's CSP is `style-src 'self'`.

## Use

Build/rebuild the harness Docker image, then open `http://<harness-host>:8200/chat/`. Enter an existing harness API key or access token. Use HTTPS through your trusted reverse proxy when sending credentials over a network.

Choose an authorized profile and optionally a workflow. Workflow and tool choices stick to the chat, and each one is saved with the chat. The workflow picker shows each skill's title and first sentence, and the chosen workflow is sent as `/skill <id>` on every turn. Automatic leaves selection to the harness. On profiles with harness MCP servers, a Tools row turns each server on or off for the chat. The choice is sent as `X-Harness-MCP`; new chats start from the profile's `mcp_default`. See [vault-mcp.md](../docs/reference/vault-mcp.md). A message that starts with `/rag` searches the knowledge base first, even when its toggle is off ([tools-and-models.md](../docs/reference/tools-and-models.md#search-the-knowledge-base-with-rag)). Profiles lock after the first message; start a new chat to switch. The server remains responsible for permissions, prompts, memory, generation settings, and compaction.

### LaTeX math

Replies and knowledge base articles draw `$…$`, `$$…$$`, `\(…\)` and `\[…\]` with KaTeX, whose fonts and stylesheet are bundled (no CDN). `src/math.js` finds the formulas before Markdown is parsed and leaves prices (`$5 and $10`), shell variables (`$HOME/$USER`) and code alone. LaTeX that KaTeX does not know, and a formula that is never closed, show as written. Only the display changes: Copy, copying a selection, and saved chats keep the LaTeX.

Formulas are drawn from script because the CSP blocks style attributes in HTML, and `vite.config.js` keeps every font a separate file because the CSP blocks `data:` fonts.

### Quick skill buttons

Once an answer is complete, the message box shows a **Run on last answer** row with a button for each built-in workflow and each of your skills (the workflow already in effect is left out). A button sends one message that applies that skill to the answer, for example turning a finished troubleshooting chat into a write-up. Text typed in the box first is sent as the instructions instead of the default request. The button's skill applies to that turn only; the chat's Workflow setting does not change.

### Projects

Projects are folders of chats, one per class or topic, shown above Chats in the sidebar. The **+** beside Projects opens the project dialog: a name, plus the profile, workflow and tools that a new chat in the project starts with (for example IT301 on `local-tools` with Local_AI_Vault and Knowledge base on). Hover a project for **+** (new chat in it) and the pencil (edit or delete). Each chat can still change its own workflow and tools from its Tools row; project defaults only seed new chats, and are trimmed to what the profile allows when the chat starts.

The **Project** picker in the chat header moves the open chat to another project or to none; on a new chat it switches which project the chat will join. Deleting a project never deletes chats: they move to Chats. Projects are saved on the harness with the chat history, keyed by identity, up to 100 per identity.

### My skills

Settings → **Skills** holds your own workflows: a name and Markdown instructions, written there or imported from a `.md` file (up to 16,000 characters, 50 skills per identity). They appear under **My skills** in every chat's Workflow menu and in the project dialog, so a project can start each new chat with one. Built-in skills stay under **Built-in**.

A skill shows in every profile until you tick profiles under **Show in profiles** in its editor; then only chats on those profiles offer it, in the Workflow menu, the project dialog and the quick skill buttons. A chat or project on another profile that had it selected falls back to Automatic. This is a display choice, not a permission.

A chosen user skill is sent as `X-Harness-User-Skill` (never as a `/skill` line). The harness loads it for the signed-in identity and adds it to that request's system prompt after the harness rules, marked as the user's own instructions: it shapes the answer and cannot grant tools or permissions or override harness policy. A skill deleted while a chat or project still uses it falls back to Automatic.

The Settings modal shows the authenticated identity and the profiles, workflows and harness tools it may use; it is read-only. The client displays streamed answers, collapsible reasoning, Markdown tables/code, LaTeX math, token usage, and compaction notices. Stop cancels the request; Copy copies a message. Clipboard access requires a browser secure context and may be unavailable over plain LAN HTTP.

Signing in exchanges the key once for a browser session (`POST /v1/session`). The harness returns an opaque `harness_session` cookie that is HttpOnly, `SameSite=Strict`, and `Secure` when served over HTTPS. Page scripts cannot read it, and the key is not kept in page memory or browser storage. A reload restores the session, and conversations are saved on the harness. Cookie-authenticated requests must also send `X-Harness-Client: chat`. A cross-origin page cannot add that header without a CORS preflight, which the harness never grants.

Sessions end after `HARNESS_SESSION_IDLE_MINUTES` without activity (default 720, so 12 hours). They also end at `HARNESS_SESSION_MAX_HOURS` after sign-in (default 168, so 7 days), however active they are. A JWT session never outlives its token. Disconnect ends the session on the server. Sessions are held in process memory, at most 256: restarting or redeploying the harness signs everyone out, and a rotated API key cannot outlive the old process. Any request that returns 401 sends the page back to sign-in with an expiry notice. Bearer credentials still work unchanged for other clients and always take precedence over the cookie. A shared service key still grants its existing shared permissions; selecting a profile does not create user isolation.

The client defines no client tools. Documents can be attached as converted text, and images where the profile's model takes them ([images.md](../docs/reference/images.md)). Vault, Python, web search and knowledge base tools run on the harness under profile policy. Reasoning is displayed but not replayed as conversation content. Failed or stopped assistant output is excluded from follow-up history. No UI system prompt, automatic title request, or second compaction layer is injected.

## Development

Use Node 22.12 or newer, from the repository root:

```bash
npm --prefix frontend ci
npm --prefix frontend test
npm --prefix frontend run build
```

Start the Python harness after building to serve `/chat/`. Without `frontend/dist/index.html`, the static route is not mounted, so backend-only development remains supported. Docker builds the frontend in a separate Node stage; its runtime remains Python.

For the Vite development server:

```bash
HARNESS_DEV_TARGET=http://127.0.0.1:8200 npm --prefix frontend run dev
```

The `/v1` development proxy targets that backend. The production client uses same-origin URLs. GET `/v1/profiles` requires authentication (bearer or chat session) and returns only authorized profile IDs, enabled skill IDs, and the default skill, not prompts or credentials.

## Validation

Node tests cover LaTeX math and the text that must not become math, history replay (only complete answers, workflow directive), the tool-selection header, saved per-chat choices, fragmented UTF-8/SSE, reasoning and usage events, server errors, missing DONE, malformed frames, authentication, and request forwarding. Python tests cover profile authorization and static-shell headers. Browser smoke testing uses a synthetic backend to verify connection, workflow selection, rendered output, usage, and disconnect. It does not establish live model quality or deployment health.

## Persistent history

The supplied Compose file enables `HARNESS_CHAT_DB=/app/chat-data/conversations.sqlite3` and mounts the named `chat-history` volume. Native development must set `HARNESS_CHAT_DB` to a writable SQLite path. Without this setting the history API returns 503, and the chat UI cannot connect; existing model APIs continue working.

History is separate from ParadeDB saved memories: it is not indexed, automatically recalled, or automatically extracted into facts. Only opening a conversation supplies its prior turns. Records are keyed by authenticated identity kind and actor ID, and checked against profile permissions on every operation. The shared lab key shares all its authorized conversations; profile names are not personal logins.

The UI saves a user turn before requesting generation, then saves the completed, stopped, or failed answer. After a chat's first save, each save sends only the new messages (PATCH), so a long transcript and its attached documents are uploaded once rather than twice a turn. Only complete assistant turns are replayed. Reasoning and token counters are shown during the current session but are not retained in the transcript. If a tab closes during generation, the user turn survives; interrupted output may not. Save failures are visible with Retry save. Concurrent updates/deletes require the latest revision, so stale tabs cannot overwrite saved changes silently.

Chats remain until explicitly deleted. Delete chat requires a browser confirmation and permanently removes the active record; backups may retain older copies. Limits: 16 MB per save, 4,096 messages per chat, 500,000 characters per message, and 1,000 conversations per identity. These are storage bounds, not model context allowances. Existing profile context/compaction policies still apply.

Authenticated API: GET `/v1/conversations?offset=0` returns summaries in pages of 100; GET `/v1/conversations/{uuid}` restores a transcript; PUT stores it using revision 0 for creation or the current revision for updates; PATCH with `{revision, messages, skill, mcp_servers, project_id}` adds those messages to the end of a saved chat and updates its options, under the same revision check and limits; DELETE requires `?revision=<current>`. Conversations carry an optional `project_id`; an unknown or deleted project is stored as none. GET `/v1/projects` lists projects; PUT `/v1/projects/{uuid}` creates or replaces one (`name`, `profile`, `skill`, `mcp_servers`); DELETE `/v1/projects/{uuid}` removes it and ungroups its chats. GET `/v1/skills` lists the identity's skills (name and first-sentence summary); GET, PUT (`name`, `content`) and DELETE `/v1/skills/{uuid}` read, save and remove one. Model APIs do not automatically write transcripts. UI chats from other applications are not imported.

### Backup and recovery

The database survives container rebuilds/recreation. Do not run `docker compose down -v`, which removes the named volume. Include it in backup planning separately from ParadeDB. From the harness deployment directory, take an online SQLite-consistent backup:

```bash
docker compose exec -T local-model-harness python -c "import sqlite3; s=sqlite3.connect('/app/chat-data/conversations.sqlite3'); d=sqlite3.connect('/tmp/chat-history-backup.sqlite3'); s.backup(d); d.close(); s.close()"
docker compose cp local-model-harness:/tmp/chat-history-backup.sqlite3 ./chat-history-backup.sqlite3
chmod 600 chat-history-backup.sqlite3
```

Move the backup to private backed-up storage, outside Git and Docker build context. For restore, stop the service, restore the SQLite backup to the volume with ownership 10001:10001, remove stale WAL/SHM sidecars only while stopped, and start the service. Keep a copy of the original database before restoring. The optional systemd backup schedule below is deployed on the harness host.

### Scheduled backups (the harness host)

`harness-chat-backup.timer` runs nightly at 02:30 America/Chicago and catches up
missed runs after downtime (`Persistent=true`). The service uses the Python standard
library SQLite online backup API while the app remains running. It verifies
`integrity_check` and the conversation table, publishes the completed database
atomically, and writes a SHA-256 manifest. Only after success does it retain the
latest 30 snapshots, including manually triggered ones. A lock prevents overlap;
a failure exits nonzero and leaves previous snapshots intact.

Destination: `/var/backups/local-ai-harness/chat-history` on the container filesystem,
with directory mode 0700 and snapshots/manifests mode 0600. This is outside the chat
Docker volume but remains on the harness host. It is not an off-container or disaster-recovery
copy. Include this directory in the Proxmox/NAS backup plan. Deleted chats can remain
in retained snapshots until their retention expires. There are no external failure
notifications configured; inspect the unit status/journal.

The deployment-specific units are in `deploy/systemd/`. They assume the checkout is
`/root/local-ai-harness` and the Docker volume path is
`/var/lib/docker/volumes/local-ai-harness_chat-history/_data`; verify/adapt these
paths before installing elsewhere. Schedule changes need `systemctl daemon-reload`
and a timer restart.

```bash
systemctl list-timers harness-chat-backup.timer
systemctl start harness-chat-backup.service
systemctl show harness-chat-backup.service -p Result -p ExecMainStatus
journalctl -u harness-chat-backup.service -n 20 --no-pager
```

To disable scheduling without deleting backups:
`systemctl disable --now harness-chat-backup.timer`.
Validation on 2026-10-13: WAL snapshot/content-restore and retention tests passed;
failure test preserved older backups. The first live snapshot's hash and isolated
restore passed (zero conversations existed at that time). No live database restore
or service restart was performed.
