# Python sandbox server (Hermes VM)

This server implements [ADR-003](../docs/adr/ADR-003-code-sandbox.md). It runs on Hermes (the sandbox VM, `<sandbox host>`) and exposes one MCP tool, `python_run`. Each call runs in a fresh
container from `harness-sandbox:py312`, with no network, a read-only root, uid 10001, no
capabilities, 1 CPU, 512 MB of RAM, 64 processes, 30 seconds and 16 KB of output per
stream, and the container is removed afterwards. At most two runs happen at once. The
only client is the harness on the harness host, which must send the bearer token.

| File | Purpose |
|---|---|
| `server.py` | FastMCP server, container invocation, output caps, token check |
| `image/` | Runner image: Python 3.12 slim with numpy, pandas, sympy, matplotlib, plus Terraform and ansible-lint (`iac_check.py`) and script linters (`lint_check.py`); see "Infrastructure checks" and "Script linters" |
| `harness-sandbox.service` | systemd unit (user `sandbox`, env from `/etc/harness-sandbox.env`) |
| `selftest.py` | Escape and correctness tests against real Docker |
| `web_server.py` | Web search (Brave) and page reader MCP server; see "Web search server" below |
| `harness-web.service` | systemd unit (user `webtools`, env from `/etc/harness-web.env`) |
| `common.py` | Bearer-token guard shared by both servers |

## One-time setup

Run these as root on Hermes (`ssh hermes-vm`, then `sudo -i`) unless noted.

1. **Snapshot first.** On the pve1 shell: `qm snapshot 300 before-sandbox`.
2. **Check for anything to keep.** Run `docker ps -a`, `ls /home`, `crontab -l` for each user,
   and `loginctl list-users`. Stop or remove whatever you no longer need, so the VM
   only runs the sandbox.
3. **Get the code.** Use a read-only deploy key, as on the harness host. Hermes' ufw blocks outbound
   port 22, so the alias uses GitHub's SSH endpoint on port 443:
   ```bash
   ssh-keygen -t ed25519 -N "" -C hermes-local-ai-harness -f /root/.ssh/local_ai_harness_deploy
   cat /root/.ssh/local_ai_harness_deploy.pub   # add as a read-only deploy key on GitHub
   printf 'Host github-harness\n  HostName ssh.github.com\n  Port 443\n  User git\n  IdentityFile /root/.ssh/local_ai_harness_deploy\n  IdentitiesOnly yes\n' >> /root/.ssh/config
   git clone github-harness:punisher1-1/local-ai-harness.git /opt/local-ai-harness
   ```
4. **Create the service user, the venv and the image:**
   ```bash
   useradd --system --no-create-home --shell /usr/sbin/nologin sandbox
   apt-get install -y python3-venv
   python3 -m venv /opt/harness-sandbox-venv
   /opt/harness-sandbox-venv/bin/pip install -r /opt/local-ai-harness/sandbox/requirements.txt
   docker build -t harness-sandbox:py312 /opt/local-ai-harness/sandbox/image
   ```
5. **Create the token and environment.** Keep the token for the harness host's `.env`:
   ```bash
   TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
   printf 'SANDBOX_TOKEN=%s\nSANDBOX_ALLOWED_HOSTS=<sandbox host>:*\n' "$TOKEN" > /etc/harness-sandbox.env
   chmod 600 /etc/harness-sandbox.env && echo "$TOKEN"
   ```
6. **Run the escape tests** before the server is reachable. All 29 must pass:
   ```bash
   cd /opt/local-ai-harness/sandbox && sudo -u sandbox -g docker /opt/harness-sandbox-venv/bin/python selftest.py <harness host>
   ```
7. **Firewall: allow TCP 8202 from the harness host only.** Hermes' ufw denies all incoming and most
   outgoing traffic, and blocks connections into the lab subnet. Add one rule:
   ```bash
   ufw allow from <harness host> to any port 8202 proto tcp comment 'Harness sandbox MCP from the harness host'
   ```
   The sandbox VM's NIC also has the Proxmox firewall on. If its input policy is DROP, add the same
   rule under the sandbox VM → Firewall in the Proxmox UI. The containers publish no ports and have
   no network, so Docker's ufw bypass for published ports does not apply.
8. **Start the service:**
   ```bash
   cp /opt/local-ai-harness/sandbox/harness-sandbox.service /etc/systemd/system/
   systemctl daemon-reload && systemctl enable --now harness-sandbox
   journalctl -u harness-sandbox -n 5 --no-pager   # expect {"event": "start", ...}
   ```
9. **Start Hermes at boot.** On pve1: `qm set 300 --onboot 1`.

## Connect the harness (the harness host)

Add the following to `/root/local-ai-harness/.env`, using the token from step 5:
```text
HARNESS_CODE_MCP_URL=http://<sandbox host>:8202/mcp
HARNESS_CODE_MCP_TOKEN=<token>
```
Then pull and recreate the container, so it picks up both the new code and the `.env`:
```bash
git pull --ff-only && docker compose up -d --build --force-recreate
```
Add `code` to the profiles that should get the sandbox in `profiles.local.yaml`. For
example, `mcp_servers: [vault, code]` on local-tools, and on local-home and local-work,
where `mcp_default: []` keeps it off until a chat turns it on. Then check and restart:
```bash
docker compose exec -T local-model-harness python scripts/check_config.py && docker compose restart
```
In `/chat/` a **Python sandbox** chip appears. Ask something that needs real arithmetic.
The activity line should end in `python_run`.

### Number check

With `verify_numbers: annotate` on a profile (it requires `code` in `mcp_servers`), the
harness compares the numbers in each final answer with the stdout of that request's
`python_run` calls. Numbers that no run printed are listed under the activity line:
```
*MCP activity (Python sandbox): python_run.*
*Unverified numbers (not printed by python_run): 117,760,000,000 · 11.3 % · 625.*
```
Rounded values (877.38 for a printed 877.38037) and percentages printed as fractions
(12.5 % for 0.125) count as printed. Thousands grouped with spaces (942 080 000 000) count as one
number when that whole number was printed; otherwise each group is checked on its own. Numbers from the user's messages, integers up to 10
and fenced code blocks are skipped. It checks provenance only: a wrong number that the
code printed passes. Each checked answer logs a `number_check` event with the counts.

Unprinted numbers that a run's code contains as literals (a latency split typed into a
dict, say) are listed on their own line rather than as unverified. The code used them, but
it did not derive them; they are the model's choices or restated givens. A model can still
type a derived number into code, so this line is not a pass:
```
*Inputs set in code (typed into a run, not derived by it): 20 · 60 · 80 · 40.*
```

The same option checks the code: each ```` ```python ```` block in the answer must be
contained in one executed run (indentation, blank lines and comments aside). Blocks that
no run contained are listed by position, which catches tidy per-section examples written
after the real work ran as one different script:
```
*Code not run as shown: Python blocks 2, 3, 6 of 6.*
```
The `number_check` log event adds `inputs`, `code_blocks` and `unrun_blocks`.
The sandbox rules tell the model that code shown in an answer must be code that ran, so
per-section examples belong in the run itself; this line measures whether it complied.

### Python runs panel

In `/chat/`, an answer that used the sandbox has a collapsed **Python runs** panel under
it: each script exactly as the sandbox received it, its output and errors, and any
failure (exit code, timeout, truncation, or a call that never ran). Compare the answer's
code and PRINTED blocks with it. The runs are saved with the conversation. The harness
sends them only to clients that ask with `X-Harness-Runs: 1`, so Open WebUI, BoltAI and
n8n responses are unchanged.

Failed and cut-off runs show on the activity line whatever the profile, for example
`python_run (exit 1) → python_run (timed out, output truncated)`, and in the reasoning
trace as `✗ exit 1`. A run cut at the 16,000-byte output cap shows `(output truncated)`,
and the `research_tool` log event carries `"truncated": true`. The model's own claims
about this, such as a manifest's `OUTPUT LIMIT HIT: no`, are not checked; these lines are.

## Infrastructure checks

The image also carries Terraform and ansible-lint, so the model can validate Terraform
and Ansible it writes. From `python_run`:
```python
from iac_check import terraform_validate, ansible_lint, terraform_providers
terraform_validate({"main.tf": main_tf})                   # offline init, validate, fmt check
ansible_lint({"site.yml": playbook, "roles/r/tasks/main.yml": tasks})   # --offline --strict
```
Each prints a report that starts with `PASS` or `FAIL` and returns True on PASS. The
sandbox rules in `code_mcp.py` tell the model to validate infrastructure code before
showing it and to label code it could not validate.

Runs have no network, so everything is downloaded at build time:
- **Terraform providers** come from `image/terraform-providers/*/main.tf`, one folder per
  set (a configuration can use only one version of a provider, so AWS 5.x and 6.x have
  their own folders). The build caches them in `/opt/terraform/plugin-cache`, and
  `image/terraformrc` installs only from there. Add a provider to a set, or a new folder,
  and rebuild. Registry and Git modules can't be fetched; the model is told to replace
  them with resources or a local module.
- **Ansible collections** come from `image/ansible-collections.yml`.
- **Terraform** itself is pinned by `TERRAFORM_VERSION` in the Dockerfile and checked
  against HashiCorp's SHA256SUMS.

The two AWS provider lines make up most of the image's 3 GB. A validate
with four providers took about 7 seconds and stayed within the 512 MB and 64-process
limits. ansible-lint runs with `--strict` because the rule that checks module arguments
(a missing required one fails at run time) is still marked experimental.

## Script linters

The image also carries PSScriptAnalyzer (on PowerShell 7), shellcheck and ruff, so the model
can check scripts it can't run here. From `python_run`:
```python
from lint_check import powershell_lint, shell_lint, python_lint
powershell_lint({"Fix-Cert.ps1": script})                  # for Windows PowerShell 5.1
powershell_lint({"Report.ps1": script}, version="7.0")     # for PowerShell 7
shell_lint({"backup.sh": script})
python_lint({"sync.py": script})
```
Reports start with `PASS` or `FAIL`, like the infrastructure checks. Scripts are parsed, never
run, so the rules in `code_mcp.py` tell the model to write "lint passed, not tested". Lint
does not check that a module's cmdlets exist: a made-up `Get-AD...` command passes. Each report
says so itself, because models repeat a tool's own wording more reliably than general rules.

- **What fails:** any PSScriptAnalyzer error or warning, shellcheck errors and warnings, and
  ruff's syntax, undefined-name and likely-bug rules. A few PSScriptAnalyzer style rules
  (`Write-Host`, singular nouns and others in `POWERSHELL_NOTES`) are printed as notes only.
- **Windows PowerShell 5.1 is the default target**, because that is what Windows ships and
  Intune runs. PowerShell 7 syntax (`??`), commands and parameters (`-Parallel`) fail.
- **.NET types that probably don't exist get a `CHECK` line,** not a failure. Types from modules,
  or from assemblies the list doesn't cover (Windows Forms, `System.Web`), only get a note.
  A name counts as known if PowerShell in the image has it or if it is in the Windows
  PowerShell 5.1 type list (`types.txt`, written by `trim_profiles.py`). Methods and
  properties are not checked.
- **`Cert:\LocalMachine\Personal` fails** (also `CurrentUser`). "Personal" is only the name Windows
  displays; the store is called `My`. Models make this mistake and PSScriptAnalyzer does not
  check paths. No other path is checked.
- **Parameters that only exist in a provider's drive** (`Remove-Item -DeleteKey` on `Cert:`,
  `Set-ItemProperty -Type` on the registry) pass with a note. PSScriptAnalyzer's 5.1 list lacks
  them; the manual below says which they are.
- **Versions and checksums** for PowerShell and PSScriptAnalyzer are pinned in the Dockerfile.
  Renovate does not update them: take the new SHA-256 from the GitHub release page and
  change both lines. shellcheck and ruff are in `image/requirements.txt`.
- **Platform profiles are trimmed at build time** (`image/trim_profiles.py`). The full set
  that PSScriptAnalyzer ships ran out of memory at 512 MB. The build fails if the trimmed
  profiles stop catching `-Parallel`.

PowerShell adds about 240 MB to the image. One lint takes 1 to 2 seconds and runs inside the
existing limits; none were loosened.

### PowerShell manual

`powershell_manual.py` lets the model look up what really exists before it writes a script:
```python
from powershell_manual import powershell_help
powershell_help("Remove-Item")                 # parameters and examples
powershell_help("Remove-Item", "-DeleteKey")   # one parameter
powershell_help("X509Certificate2", "Delete")  # NOT FOUND, with the real members
```
- **Commands and about_ topics** come from Microsoft's
  [PowerShell-Docs](https://github.com/MicrosoftDocs/PowerShell-Docs) (`reference/5.1` only,
  [CC BY 4.0](https://github.com/MicrosoftDocs/PowerShell-Docs/blob/main/LICENSE.md)). The build
  removes page metadata and links. The newer versions are left out so that their features are
  not mistaken for 5.1's.
- **.NET types** come from PSScriptAnalyzer's recording of a real Windows PowerShell 5.1.
- **Not covered:** separate modules (ActiveDirectory, PKI, Microsoft Graph, Intune) and
  assemblies PowerShell does not load at start (Windows Forms). These are reported as not
  covered, not as wrong.
- **To update it,** change `POWERSHELL_DOCS_COMMIT` in the Dockerfile and build. The build stops
  and prints the new checksum for `POWERSHELL_DOCS_SHA256`. The build host must be able to reach
  `github.com` and `codeload.github.com`.

## Updating

```bash
cd /opt/local-ai-harness && git pull --ff-only
docker build -t harness-sandbox:py312 sandbox/image          # if image/ changed
/opt/harness-sandbox-venv/bin/pip install -r sandbox/requirements.txt   # if requirements changed
cd sandbox && sudo -u sandbox -g docker /opt/harness-sandbox-venv/bin/python selftest.py <harness host>
systemctl restart harness-sandbox
```

## Settings

Both servers read optional settings from their env file (`/etc/harness-sandbox.env`,
`/etc/harness-web.env`). The defaults below are what the setup steps assume; change them
only with a reason.

| Variable | Server | Default | What it controls |
|---|---|---|---|
| `SANDBOX_TOKEN` | sandbox | (required) | Bearer token the harness must send |
| `SANDBOX_ALLOWED_HOSTS` | sandbox | `127.0.0.1:*,localhost:*` | Host headers the MCP transport accepts |
| `SANDBOX_BIND` | sandbox | `0.0.0.0` | Listen address |
| `SANDBOX_PORT` | sandbox | `8202` | Listen port (match the ufw rule) |
| `SANDBOX_IMAGE` | sandbox | `harness-sandbox:py312` | Runner image each call starts |
| `SANDBOX_DOCKER` | sandbox | `docker` | Docker CLI to invoke |
| `SANDBOX_TIMEOUT_SECONDS` | sandbox | `30` | Wall-clock limit per run |
| `SANDBOX_MAX_CONCURRENT` | sandbox | `2` | Runs allowed at once |
| `WEB_TOKEN` | web | (required) | Bearer token the harness must send |
| `WEB_ALLOWED_HOSTS` | web | `127.0.0.1:*,localhost:*` | Host headers the MCP transport accepts |
| `WEB_BIND` | web | `0.0.0.0` | Listen address |
| `WEB_PORT` | web | `8203` | Listen port (match the ufw rule) |
| `WEB_MAX_CONCURRENT` | web | `4` | Calls allowed at once |
| `WEB_DAILY_SEARCH_LIMIT` | web | `300` | Searches per UTC day |
| `WEB_READ_CHARS` | web | `48000` | Characters of one page `web_read` returns (4,000 to 120,000). The harness applies its own `HARNESS_WEB_READ_CHARS` too; the smaller wins |
| `BRAVE_API_KEY` | web | (required for search) | Brave Search API key |

## Operations

- **Logs:** `journalctl -u harness-sandbox`. One JSON line per run, with metadata only.
- **Disable:** remove `code` from the harness profiles, or run
  `systemctl disable --now harness-sandbox`. Harness calls then fail with `sandbox_unavailable`.
- **Leftover containers:** the server removes them at startup.
  `docker ps -a --filter label=harness-sandbox=1` should normally be empty.
- **Rollback:** restore the `before-sandbox` snapshot on pve1.


# Web search server (Hermes VM)

`web_server.py` exposes three MCP tools on TCP 8203:
- `web_context` queries Brave's LLM Context API (`/res/v1/llm/context`) and returns only the
  passages of up to 8 pages that match the query, with title, URL and date. The model picks
  a budget of 1,024–8,192 tokens (default 2,048); half of it may come from one page, and
  the server also caps the text at 32,000 characters. It uses the same Brave key and Search
  plan, and counts against the same daily limit as `web_search`.
- `web_search` queries the Brave Search API and returns up to 8 results, each with a title,
  URL, snippet, up to three extra snippets and its age.
- `web_read` fetches one public page and returns up to `WEB_READ_CHARS` characters of readable
  text (default 48,000, enough for a typical GitHub release page),
  plus up to 50 of its links (absolute http(s), outside navigation and footers). The harness
  shows the links to the model only under `HARNESS_WEB_POLICY=home`.

The Brave key lives only in `/etc/harness-web.env`. The server runs as its own `webtools`
user with no Docker access and no capabilities, and the systemd unit sandboxes it.

Guards on `web_read`:
- The harness adapter (`web_mcp.py`) only asks for URLs that a search returned in the same
  request or that the user wrote; it refuses others before they reach this server
  ([ADR-005](../docs/adr/ADR-005-web-read-seen-urls.md)).
- Only http(s) URLs on the default ports, with no credentials in the URL, are accepted.
- Every address a host resolves to must be public, and that check is repeated after each
  redirect, up to 5. This blocks <lab subnet> and also your other LANs (for example
  192.168.0.0/16 and Tailscale 100.64.0.0/10), which Hermes' ufw does not block outbound. ufw's lab rule is
  the second layer.
- A response body is capped at 2 MB, and only text content types are accepted.
- Searches (`web_search` and `web_context` together) are capped at `WEB_DAILY_SEARCH_LIMIT` per UTC day (default 300) to protect the
  prepaid credits. At most four calls run at once. Logs record only the tool, status, result
  count and page host.

## Setup

As root on Hermes, after the sandbox setup above (it reuses the clone and the venv):

```bash
cd /opt/local-ai-harness && git pull --ff-only
/opt/harness-sandbox-venv/bin/pip install -r sandbox/requirements.txt
useradd --system --no-create-home --shell /usr/sbin/nologin webtools
TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
printf 'WEB_TOKEN=%s\nWEB_ALLOWED_HOSTS=<sandbox host>:*\nWEB_DAILY_SEARCH_LIMIT=300\nBRAVE_API_KEY=\n' "$TOKEN" > /etc/harness-web.env
chmod 600 /etc/harness-web.env && echo "$TOKEN"
```

Paste your Brave key after `BRAVE_API_KEY=` in `/etc/harness-web.env`, using an editor on
Hermes so it never appears in shell history or chat. Then open the port to the harness host and start
the service:

```bash
ufw allow from <harness host> to any port 8203 proto tcp comment 'Harness web MCP from the harness host'
cp /opt/local-ai-harness/sandbox/harness-web.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now harness-web
journalctl -u harness-web -n 5 --no-pager   # expect {"event": "start", "port": 8203, ...}
```

## Connect the harness

In the harness host's `.env`, using the token printed above:
```text
HARNESS_WEB_MCP_URL=http://<sandbox host>:8203/mcp
HARNESS_WEB_MCP_TOKEN=<token>
```
Then `git pull --ff-only && docker compose up -d --build --force-recreate`. In
`profiles.local.yaml`, add `web` to `mcp_servers` on local-tools, local-home and local-work.
Keep it out of `mcp_default`, so it starts off and spends credits only when you turn on the
**Web search** chip. On local-tools that means `mcp_default: [vault, code]`. Run
`check_config.py`, then restart.
