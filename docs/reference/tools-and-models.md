# UI tools and automatic backend selection

Implemented 2026-09-10. Stable public profile IDs now follow the single model loaded
in vLLM. A fourth profile, `local-tools`, transports OpenAI function calls for a client
such as BoltAI or Open WebUI. It does not execute tools inside the harness host.

## Start with BoltAI

1. Keep the existing custom OpenAI-compatible provider pointing to
   `http://<harness host>:8200/v1` with the harness key.
2. Refresh its models and select **local-tools**. If your BoltAI version requires
   manual model entry, use exactly `local-tools` and enable its tool/function capability.
3. Attach the search tool you already configured in BoltAI to that conversation.
   If none is configured, configure a supported search service or MCP search server
   in BoltAI first. Provider-native hosted tools such as `web_search_preview` are
   not OpenAI function definitions and cannot be passed to a local vLLM model.
4. Ask for a current, public fact with source links. Check BoltAI's tool activity and
   the returned URLs. Then ask a follow-up that needs the previous search result.

BoltAI v2 documents Settings → Plugins for search providers and the composer Tools
button for per-chat selection. Your version may label these differently. Search
credentials remain in BoltAI; the harness does not need a search-provider account.
Sources: [BoltAI search tools](https://help.boltai.com/articles/0378405-use-web-search-and-local-file-tools-in-boltai-v2),
[Open WebUI native tools](https://docs.openwebui.com/features/extensibility/plugin/tools/).

For Open WebUI, select `local-tools` and attach the desired native tools. Keep client
tools off on assistant, creative, and demo research. That research profile retains
its separate harness-owned synthetic-note loop and existing grants.

## What executes where

```mermaid
sequenceDiagram
  participant UI as BoltAI / Open WebUI
  participant H as Harness local-tools
  participant V as vLLM
  participant S as Search provider / MCP server
  UI->>H: User history + attached function schemas
  H->>V: Server policy + validated history + schemas
  V-->>H: Assistant tool_calls
  H-->>UI: Tool-call IDs, names and JSON arguments
  UI->>S: Execute under UI permissions / approval
  S-->>UI: Search results
  UI->>H: Original history + assistant calls + matching tool results
  H->>V: Validated continuation
  V-->>UI: Answer through harness
```

The profile accepts any properly shaped client function definition, not just names
that look like search. This is intentionally a **trusted-client transport**, not an
enterprise tool authorization service. Tool names/descriptions are supplied by the
client and cannot prove that a tool is read-only or safe. Limit attached tools and
approve writes in the UI/executor. The harness never runs shell commands, performs
web fetches for these tools, or obtains their credentials. The model's tool choice
is a request for execution, not proof that execution happened.

In JWT mode, access requires both the profile grant and `client_tools: true` in the
verified role grants. Existing roles omit that flag and therefore have no access.
The personal lab service key has access. Tool identities, argument validation against
the real executor's schema, destination restrictions, write approval and per-resource
access remain executor responsibilities. For enterprise use across changing UIs,
use harness-owned registered tools with independently authenticated execution instead.
Client-returned results are untrusted evidence, not authenticated execution receipts.

The bridge validates typed schemas, JSON-object arguments in returned history, unique
call IDs, matching results, and complete exchanges. No pending call may be bypassed
by a new user turn. At most 128 definitions and 16 calls per assistant message are
accepted. `auto`, `none`, `required`, and a named attached function are supported.
Parallel calls default off but may be explicitly requested. System/developer messages
are still discarded; historical reasoning fields are still stripped. Content is text
only; multimodal and provider-specific hosted tool formats remain unsupported.

The bundled HTTP request cap is now 1 MiB (previously 256 KiB), so longer model
windows are not prematurely limited by a roughly 64k-token English transcript.
The 512-message cap and exact token budgets still apply. Larger requests consume more
CPU/memory while validating and counting; adjust the ceiling deliberately.

The UI runs the loop across separate API calls. Per-request context/output/deadline
limits apply, but there is no cross-request tool-call quota or durable tool ledger.
Configure a loop/iteration limit in the client. Cancellation cannot undo an action
already performed by the client. No automatic retry is added by the harness.

## Compaction and saved memories

Compaction splits at user-turn boundaries, keeping the current question and its
assistant-call/tool-result links intact. Oversized current tool results can now be
summarized as explicitly lossy evidence; current user text and call IDs/arguments stay
verbatim. Older complete exchanges can be summarized
as quoted JSON data; they are never replayed as executable calls. Tool schemas are
included in exact token counts. Oversized questions/schemas and work-limit failures
can still be rejected. See [boltai-attachments.md](../troubleshooting/boltai-attachments.md). The summary model never receives executable tools.
Memory recall uses the most recent **user** text even when the request ends with a
tool result; recalled context is attached to that user turn, never forged into a tool
result. This does not enable automatic memory saving. UI memory tools store wherever
the UI configures them, not automatically in ParadeDB.

## Switching vLLM models

All bundled profiles set `backend_model: auto`. Every request queries `/v1/models`,
requires exactly one advertised ID, reads its `max_model_len`, and resolves one
request-local profile used for tokenization, summaries and generation. No restart of
the harness is needed just because the served model changes. UI model IDs stay stable.

Unknown models use the backend's generation defaults: the bundled base profile has
null temperature/top-p/presence penalty and empty backend options, so those fields
are omitted. With `--generation-config auto`, vLLM can use the model's supplied recipe;
this is not a guarantee that every model ships good defaults. It is not possible to
infer an arbitrary model card's ideal thinking mode automatically. Add an exact-ID
preset when a model needs deliberate overrides.

`backend_presets.qwen3.8-27b` preserves the tested Qwen values, including assistant/tools
thinking off and creative/research medium. No Qwen template kwargs are sent to an
unknown MoE model. Keep served model names distinctive; reusing `qwen3.8-27b` for a
different model would deliberately select the Qwen recipe.

| Profile | Qwen context / output | Other model context ceiling / output |
|---|---:|---:|
| local-assistant | 16,384 / 2,048 | 131,072 / 2,048 |
| local-creative | 16,384 / 8,192 | 131,072 / 8,192 |
| local-research | 32,768 / 8,192 | 131,072 / 8,192 |
| local-tools | 131,072 ceiling / 4,096 | 131,072 / 4,096 |

Effective context is the smaller of the selected profile/preset window and vLLM's
advertised capacity. Output and margin still reserve space, and compaction starts
at 85% of usable input. The lab backend advertised **75,000** on this deployment check;
this is a dated observation, not a configured promise. Switching to an MoE does not
by itself guarantee a longer context window or faster generation.

If multiple models/aliases are advertised, auto returns a clear 503 instead of choosing
an arbitrary first model. Pin `backend_model` to the desired ID in that case. Exact-ID
presets also apply to pinned profiles, but their context capacity is operator-verified;
only auto discovery caps it dynamically. Missing capacity metadata or an output budget
that cannot fit also fails closed. A backend swap during an in-flight request can fail;
the harness does not silently retry against another model.

vLLM still owns the correct chat template, reasoning parser, tool-call parser, GPU/KV
allocation and maximum model length. Change those launch settings for the new model.
Models must support text chat and vLLM's chat `/tokenize`; tool profiles additionally
need functioning tool parsing. A reasoning-only model that cannot complete a bounded
summary may reject compaction until an appropriate model preset is configured.

### Inkling 2 Mini presets

Every bundled profile with a `qwen3.8-27b` preset also has an `inkling-2-mini` preset,
ready for a swap. They apply only when vLLM serves that exact ID, so they change nothing
while Qwen runs. Each one keeps the profile's Qwen thinking cap and context window, sets
reasoning effort to `high`, and drops Qwen's sampling extras:

- `temperature: 1.0`, the only sampling value in the model's `generation_config.json`.
  `top_p` and `presence_penalty` are null, and no `top_k`, `min_p` or
  `repetition_penalty` is sent. Tune these after real use; the model card gives no others.
- `chat_template_kwargs: {reasoning_effort: high}` in every profile, the template's
  default. Inkling's template accepts `none`, `minimal` (0.1), `low` (0.2), `medium`
  (0.7), `high` (0.9), `xhigh` and `max` (both 0.99) or a number from 0 to 0.99. The value
  becomes a system line ("Thinking effort level: 0.9") that tells the model how long to
  think. It does not change the looped layers: the middle 12 layers always run three
  times (`num_passes: 3`, `is_varloop: false` in `config.json`), so the time per token is
  the same at every effort and higher effort costs only extra reasoning tokens. It has no
  `enable_thinking`; even `minimal` still reasons a little.
- The thinking cap is kept because the card warns that the model can get stuck in long
  reasoning loops and recommends limiting output.

The vLLM launch must match:

- vLLM 0.35 or later (the recipe needs the nightly until then), on a build with kernels
  for the GPU. On 2026-11-21 the test image had none for RTX 50-series (sm_120).
- `--served-model-name inkling-2-mini`. Without it vLLM serves the repository ID
  `thinkingmachines/Inkling-2-Mini` and no preset applies.
- `--reasoning-parser inkling`, plus `--enable-auto-tool-choice --tool-call-parser inkling`
  for tool profiles. Keep `--generation-config auto`; drop Qwen's custom chat template
  and its Mamba flags.
- `--max-model-len` sized for the cards; profiles cap context at the advertised value.

On the first run, check that a request with `thinking_token_budget` is accepted with the
Inkling reasoning parser (`local-tools`, `local-bench` and `it-troubleshoot` send a fixed
budget; ratio profiles send one per call). Then run the benchmark prompts with
`local-bench` and compare against the Qwen results.

### Qwen4-35B-A3B presets

Every bundled profile with a `qwen3.8-27b` preset also has a `qwen4-35b-a3b` preset, a copy
of the profile's Qwen 3.8 preset with one change: `reasoning_effort: medium` becomes `high`.
Qwen4's encoder accepts only `xhigh`, `high`, `low` and `off`, and rejects anything else;
`high` is its default ("common tasks"), with thinking that the model card describes as more
concise than earlier Qwen releases. `enable_thinking: true` may be combined with `low`,
`high` or `xhigh`; `enable_thinking: false` means `off` and conflicts with any other effort.
Sampling, context windows, thinking caps and `max_images` are kept, because Qwen4's
recommended sampling matches Qwen 3.x (thinking: temperature 1.0, top_p 0.95, top_k 20,
min_p 0, presence 0; non-thinking: 0.7, 0.8, 20, 0, presence 1.5), so a profile's tuning
keeps its meaning.

The vLLM launch must match:

- A build that supports `Qwen4ExpForConditionalGeneration`. vLLM 0.35 does not; the recipe
  asks for 0.36 or the dedicated `vllm/vllm-openai:qwen4` image.
- `--served-model-name qwen4-35b-a3b`, `--trust-remote-code` (the tokenizer and chat
  encoder ship as Python in the model repository), `--reasoning-parser qwen4` and, for tool
  profiles, `--enable-auto-tool-choice --tool-call-parser qwen4`.
- On cards where the KV cache must be pinned with `--kv-cache-memory`, leave room for the
  vision encoder (see [images](images.md)) or images run the server out of memory.

`/tokenize` with `messages` and `add_generation_prompt` returns the same count as the chat
request's `prompt_tokens`, so `token_count_mode: vllm` works unchanged.

### Muse Glimmer 1.5 30B presets

Every profile with a `qwen4-35b-a3b` preset also has a `muse-glimmer-1.5-30b` preset with the
same effort, context window, thinking cap and image limit, and Meta's recommended sampling
(temperature 1.0, top_p 0.95, top_k 64). The chat template accepts `low`, `medium`, `high`
and `xhigh`, defaults to `xhigh`, and has no off switch, so summary calls send `low`.

The vLLM launch must match:

- A build with Muse Glimmer 1.5 support (draft vllm-project/vllm#75696 on 2026-12-18; not in 0.35).
- `--served-model-name muse-glimmer-1.5-30b`, `--reasoning-parser muse_glimmer`, and for tool
  profiles `--enable-auto-tool-choice --tool-call-parser muse_glimmer`.
- `--reasoning-config` with start ` to=self<|message|>` (leading space included) and end
  `<|eom|>`, until vllm-project/vllm#54462 merges. Without it, vLLM answers any request that
  carries a thinking cap with HTTP 400.

Response headers identify the resolved model and context:
`X-Harness-Backend-Model`, `X-Harness-Context-Window`. The profile fingerprint covers
all configured recipes; logs identify the actual backend and effective sampling.

## Test model endpoint (Settings › Test model)

To try a model the main vLLM server can't run yet (for example Inkling 2 Mini before a
vLLM release supports the GPUs), point a second endpoint at any OpenAI-compatible server:
Unsloth or another llama.cpp build, LM Studio, or a hosted API. `GEN_URL` is unchanged.

1. Start the model server. Note its base URL (ending in `/v1`) and the model ID it serves.
   In the harness `.env`, list its host in `HARNESS_TEST_ENDPOINT_HOSTS` (comma-separated
   `host` or `host:port`, for example `gpu-node:8888`) and restart the harness. Unset, the
   feature is off. An admin can choose only listed hosts, so an admin account alone can't
   send other people's test-profile chats to a server of its choosing; the list is checked
   again on every request.
2. In `/chat/`, open **Settings › Test model** (shown to groups with `accounts_admin`).
   Enter the base URL, model ID, an API key if the server needs one, and optionally the
   server's context window. Save, then **Check connection**: it lists the served models
   and says whether yours is among them.
3. Add profiles that use it to `profiles.local.yaml` and grant them to your group in the
   identity config (a profile no grant lists never appears). For an A/B test, clone an
   existing profile with a YAML merge key so only the backend differs.

   A merge key (`<<: *name`) only works with an anchor (`&name`) defined earlier in the
   same file. The tracked `profiles.yaml` sets `&it_troubleshoot`, but `profiles.local.yaml`
   replaces that file entirely, so its own copy of the profile needs the anchor too. A live
   file copied before the anchor was added won't have it; add it to the existing profile's
   key line, or startup fails with `found undefined alias`:

   ```yaml
   it-troubleshoot: &it_troubleshoot   # add the anchor here if this line lacks it
     # ...the existing profile...
   it-troubleshoot-inkling:
     <<: *it_troubleshoot
     backend: test
     token_count_mode: unsloth   # or llamacpp (llama.cpp server), sglang (SGLang server)
     backend_presets: {}         # the Qwen presets don't apply; add one keyed by the saved model ID
   ```

   `backend_model` is replaced by the model ID saved in Settings. The merge is shallow: a
   key you set (such as `backend_presets`) replaces the whole value from the original.
   Before restarting, check the file with `scripts/check_config.py` (see
   [deploy/README.md](../../deploy/README.md)); a bad alias or indentation fails there
   instead of at startup.

### Counting modes for the test endpoint

Tools, compaction and research need an exact prompt-token count before every round. Pick
the mode the test server supports:

| `token_count_mode` | Server | Calls |
|---|---|---|
| `unsloth` | Unsloth Studio (`unsloth studio`) | `POST /v1/chat/count_tokens` with messages and tools |
| `llamacpp` | A llama.cpp `llama-server` started with `--jinja` | `POST /apply-template`, then `POST /tokenize` of the rendered prompt |
| `vllm` | Another vLLM server (for example a nightly build) | `POST /tokenize` |
| `sglang` | An SGLang server (`sglang serve`) | `POST /v1/tokenize` with messages and tools |
| `utf8_estimate` | Anything OpenAI-compatible | No call; a byte estimate, so plain chat only |

Unsloth Studio runs its own llama.cpp server on a private localhost port, so its
`/apply-template` isn't reachable; use `unsloth` mode with Studio's port. On 2026-11-27,
Studio's count matched the prompt tokens of a real Inkling 2 Mini request exactly (136 and
136, with one tool), and a harness research loop (search, read, cited answer) ran end to
end through it.

SGLang's `/v1/tokenize` renders the chat template itself. The harness leaves out
`add_generation_prompt`, which SGLang refuses for models without a Jinja template (such as
Inkling 2 Mini); without it, the count matches the prompt the chat call sends. On
2026-12-05, against Inkling 2 Mini on SGLang, the counts matched the chat call's prompt
tokens exactly with and without tools and across a tool round (26, 111, 85 and 170). SGLang
accepts `thinking_token_budget` but ignores it, so a preset's thinking cap has no effect
there. Images stay `vllm`-only until SGLang's count is shown to include image tokens.

Everything a test profile sends goes to the test server, including knowledge base, vault
and web results. Use tool profiles only with a server you run yourself. Studio accepts the
harness's vLLM-only fields such as `thinking_token_budget` without error; whether it acts
on them is not verified. `/health/ready` ignores test profiles.

The endpoint is stored in the harness database (`HARNESS_CHAT_DB`), the API key in plain
text there; it is never returned to the browser and is sent only to that endpoint, with
its own client, so `GEN_API_KEY` never reaches it. `/health/ready` ignores test profiles.
Changes apply to the next request; no restart is needed.

## Rollback

Set `client_tools: false` or remove `local-tools` to disable the bridge. Pin backend IDs
and verified windows to disable automatic model following. Restart after config edits.
Restore `/root/harness-before-ui-tools-20260910.tar` on the harness host for a full runtime rollback; no database schema,
password, vLLM launch flag, or frontend configuration changed in this release.

## Validation record

164 automated tests passed, including a real disposable UTF-8 PostgreSQL database.
Tests cover model swaps and ambiguous/undersized catalogs, exact-ID recipe selection,
tool history validation, streaming calls, disabled profiles, JWT grants, memory recall
on tool follow-ups, compaction with current/older tool exchanges, usage preservation,
and protected metrics access. Model swaps were simulated; the lab GPU was not switched.

Live checks on the harness host passed for all four profiles, default streaming usage, an actual
model-generated `search_web` call followed by a synthetic result and final answer,
reasoning metadata handling, rejection on non-tool profiles, and authenticated metrics.
No search provider was called during the fixture test. Actual BoltAI tool selection
and provider execution remain a UI acceptance check for the owner.

A live long-history `local-tools` follow-up compacted an older filler-heavy turn in
one call, retained the current tool-result marker, and correctly distinguished
fictional home RTX 5090 from work RTX A4000. Its 16.06-second elapsed time is a synthetic
example, not a performance guarantee. No persistent memory was saved by these live tests.

### Open WebUI: tools (too_long)

The previous request schema capped tool definitions at 32. A client advertising
more functions failed before inference even on a tool-enabled profile. The generic
“text chat only” suffix was misleading. The cap is now 128; requests over that
limit report the cap and suggest disabling unused tools/toolkits. Other validation
errors identify the invalid field without claiming that tools are disabled.
Tool catalogs are forwarded intact and included in token counting. Request-byte
and context limits still apply, and non-tool profiles still reject client tools.
This addresses the reported schema error; the actual Open WebUI catalog was not
captured or changed.

## Thinking defaults, 2026-10-09

All bundled Qwen chat profiles, including optional deployment-only packs, now enable
medium thinking in their exact-ID `qwen3.8-27b` preset. Previously assistant/tools/
home/work and the optional pack's profiles disabled it; creative/research already used medium.
Unknown model IDs still inherit backend defaults rather than receiving Qwen-specific
template arguments. Compaction summary requests deliberately disable thinking;
`preserve_thinking: false` still prevents historical reasoning from being carried
forward and does not disable reasoning for the current answer.

Output budgets are unchanged and cover reasoning plus the final response. Inspect
finish_reason and usage if a complex request consumes the budget before answering.
Benchmark chat generation separately from compaction calls.

## Search the knowledge base with /rag

The model normally decides whether to call `rag_search`. Start a message with `/rag` to
make that search its first tool call, on any turn of a chat:

```text
/rag how do I create bulk users in ADManager Plus?
/rag "it help" how do I create bulk users in ADManager Plus?
```

- It applies to that message only. After the first search the model may search again, use
  the chat's other tools, or answer.
- It works on any profile that lists `rag` in `mcp_servers`, even when the chat has the
  knowledge base turned off. The decision gate cannot drop it. Other profiles return 400,
  as does a `/rag` with no question. Identity grants still apply.
- A quoted phrase right after the command is tried as a collection name for that first
  search. If it is not a collection, everything is searched, so quoting an error message is
  safe.
- With `/skill`, put `/skill <id>` first and `/rag` second. The chat UI does this when a
  workflow is picked.
- Clients that put text before the user's message prevent recognition, as with `/skill`.

The model still writes the query, so `/rag` guarantees a search, not a good match or a
document that holds the answer. The activity line under the reply shows `rag_search` when
it ran. The harness sends a named `tool_choice`; a model server that ignores it gets a 502
with `forced_search_not_followed` rather than an answer from memory.

## Check one claim with /check

Asked "are you sure?", a model tends to defend what it just said. `/check` sends one claim to
the model with none of the chat around it, and asks it to disprove the claim:

```text
/check Baker Island (UTC-12) is the first place on Earth to enter a new day
```

The reply gives the verdict, the exact claim that was checked and the deciding evidence. The
model's working is in the reasoning trace.

| Verdict | Meaning |
|---|---|
| Supported, Refuted | A Python run or steps worked out in the reasoning settled it |
| Couldn't verify | Nothing available could settle it. This says nothing about whether the claim is right |

It is off by default. To turn it on, add this to a profile that lists `code` in `mcp_servers`:

```yaml
claim_check: true
```

- It is manual: only a message that starts with `/check` runs it. Other profiles return 400, as
  do an empty claim, one over 2,000 characters, images and attached documents.
- The model sees only the claim, so write it to stand alone ("The last usable host in
  10.0.0.0/23 is 10.0.1.254", not "that address is right").
- The Python sandbox is on for that message whatever the chat has selected, and the caller's
  identity must grant `python_run`. The chat's other tools, workflow, memory and profile prompt
  are left out. Sampling, thinking effort and output limits come from the profile. The prompt was
  benchmarked with Qwen4 at high effort; lower effort is untested.
- The harness decides the final verdict. An answer from memory becomes "Couldn't verify", as
  does one that cites a tool when no Python run finished cleanly and printed something, one
  with no usable verdict, and one that used up its output limit.
- The harness cannot tell whether what a run printed was relevant, or whether worked steps are
  correct. A Supported verdict is strong evidence, not proof.
- The sandbox has no network. Facts such as RFC numbers or event IDs come back as "Couldn't
  verify", with the source that would settle them.
- With `/skill`, `/check` still works but the workflow is ignored.
- A check usually takes under a minute, and a hard one several. It uses one request slot.
