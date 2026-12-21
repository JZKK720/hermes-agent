# Plan 014 — Reconcile the cubecloud `HERMES_HOST_PORT` and settle the 8642 control-plane wiring

Status: **analysis complete; `data/config.yaml` compression fix applied and verified. Compose edits pending decision.**
Scope: `cubecloud-agent` deployment wrapper ⇄ this repo's `hermes-gateway`, and the
Hermes integration paths in `cubecloud-agent/cubecloud_agent/inner/`.
Measured 2026-12-21 against `f163ea4c7eb` (hermes-agent) and the running
`cubecloud-agent-full` / `cubecloud-stack` projects.

---

## 1. Correction: two claims from the previous analysis were wrong

### 1a. `HERMES_HOST_PORT=18642` is dead configuration, not a bug

The premise was that cubecloud was pinning Hermes to 18642 and needed
reconciling to 8642. It does not, and reconciliation is not required:

- `HERMES_HOST_PORT` is consumed **only** by `docker-compose.quickstart.yaml:259`
  and `docker-compose.all-in-one.yaml:226`, and only by the compose-internal
  `hermes-gateway` service.
- That service is **dropped** in the active override:
  `docker-compose.override.yml:19` sets `hermes-gateway: !reset null`.
- Verified: `docker compose -f docker-compose.quickstart.yaml -f docker-compose.override.yml
  -f docker-compose.asr.yml config --images` lists five images and **zero**
  hermes images. `docker compose -p cubecloud-agent-full ps --services` returns
  `qwen3-asr`, `cubecloud-agent-host`, `cubecloud-agent-server`, `postgres`,
  `qwen3-tts` — no gateway container.
- Therefore `HERMES_IMAGE_TAG=sha-aa4f01a…` in `deploy/docker/.env` is **also
  dead**. The earlier caution that cubecloud ran a stale image was wrong: it
  runs no Hermes image at all.

Every live path already resolves to 8642:
`EXISTING_HERMES_PORT=8642` → `HERMES_BASE_URL=http://host.docker.internal:8642/v1`
(`docker-compose.override.yml:44`) and `HERMES_VOICE_URL=...:8642`
(line 34, 42). The `18642` value and its comment ("publish on a free port")
describe a container that never starts. It is harmless, and should be marked
as such rather than "fixed".

**The one thing worth doing:** comment the two dead variables, or delete them.
Leaving them implies an in-stack gateway that does not exist and that a reader
will look for — which is exactly what happened here.

### 1b. The 8642 API path *does* run the policy-hook mechanism

The premise was that the OpenAI-compatible API path has no `pre_tool_call`
hook, so cubecloud policies would apply to the CLI path and not the API path.

**Wrong.** `gateway/platforms/api_server.py:3883` calls
`agent.run_conversation(**conversation_kwargs)` — the same turn loop the CLI
uses. `invoke_tool` in `agent/agent_runtime_helpers.py:1971` is the shared tool
path, and it dispatches `_dispatch_pre_tool_call_hooks` with
`api_request_id=getattr(agent, "_current_api_request_id", "")`. That keyword
exists specifically because API-driven turns run this code. Confirmed by
inspecting the running module: `'run_conversation' in inspect.getsource(api_server)` → `True`.

So `pre_tool_call` fires on the 8642 path identically. The real difference is
**registration**, not capability: the deployed `data/config.yaml` has
`hooks_auto_accept: false` and no `hooks:` block, so no hook is registered at
all — on either path. Both paths are equally unhooked today.

This changes the recommendation: do not conclude "route tool turns through the
CLI to get policy". Get policy by **registering the hook in config**, which
covers both paths at once.

## 2. Correction: 9119 does not add a process to 8642

The premise was that moving the dashboard into the gateway "grows a second UI
surface on 9119" in the same 8642 process. It does not — they are separate
listeners in separate code paths:

- 8642 is the **API server adapter**: its own `aiohttp` app, its own
  `web.AppRunner` and `web.TCPSite` (`gateway/platforms/api_server.py:1058-1059,
  4113`), started as a platform adapter.
- 9119 (webapp) is the **gateway listener**: `start_gateway_api` →
  `web.Site` serving `hermes_cli.web_server.app` with `web_dist` swapped
  (`gateway/run_runtime_listener.py:110`, `gateway/run_api.py:121-122`), planned
  by `listener_plan` from `webapp.enabled/host/port`.

They share one process and one PID namespace but bind different ports, so a
probe on 8642 answers "is the API adapter up", which is what Foundry needs. The
`/health` on 8642 returning `{"status":"ok","version":"1.0.8"}` is the API
adapter, unaffected by the webapp coming up on 9119.

Currently the gateway process listens on **8642 and 8644 only** (verified from
`/proc/net/tcp` inside the container). After the webapp move it will also hold
9119. Foundry's 8642 probe stays meaningful.

## 3. What was actually done

`data/config.yaml` had one invalid enum value:

```yaml
auxiliary:
  compression:
    provider: main      # invalid
```

`hermes_cli/config_defaults_auxiliary.py:10` defines the valid shape as
`{"provider": "auto", ...}`, and `config_defaults.py:736` documents
`provider "auto" = inherit the main model`. `"main"` is not a provider name, so
`hermes doctor` reported `auxiliary.compression.provider 'main' does not
resolve`, and compression silently fell back to the main model.

Changed to `provider: auto` (which is what "main" was reaching for), restarted
`hermes-gateway`, and re-ran `hermes doctor`: the warning is **gone**. Remaining
issue count dropped from 3 to 2, and neither remaining item is compression.

Note the model (`ornith-1.5:9b`) is served by Ollama — verified against
`/v1/models` — so the block now resolves end to end.

The fork's own `docker/hermes-config.yaml` template never set this key, and
`cli-config.yaml.example` is clean. Only the long-lived deployed config had
drifted, which is expected: the template seeds a *new* home and the deployed
file has been edited in place since.

## 4. The settled recommendation, revised

| Workload | Path | Why |
|---|---|---|
| Foundry / cubecloud-agent orchestration | **8642** | Stateless HTTP, survives queuing and retries, no CLI binary, survives being called from another process. Already wired: `HERMES_BASE_URL`, matching `HERMES_API_KEY` (verified byte-identical to this repo's `API_SERVER_KEY`), and a live `/v1/stack/status` reporting `hermes: ok`. |
| Tool-executing turns needing cubecloud policy | **cubecloud harness** (per-session `HERMES_HOME`, CLI or native bridge) | The policy hook needs `_OMNIGENT_SESSION_ID`, which only the harness can bake into a per-session wrapper. A static gateway hook would fail open (§4a). |
| Tool-executing turns needing a static guard | **8642, after registering the hook** | Session-agnostic hooks (allow/deny lists) work here and cover CLI + API at once. |
| Never | `hermes-native` (tmux) | Injects into an already-running pane; UI bridge only. |

The single prerequisite for the split: **register a `pre_tool_call` hook and set
`hooks_auto_accept: true`** in `data/config.yaml`, because the gateway is
non-interactive and cannot answer the registration prompt itself
(`config_defaults.py:1683-1686`). Without that, both paths are unguarded and
the split buys nothing.

### 4a. Why that prerequisite cannot be a static config edit

A static `hooks:` block is the obvious fix, and it is **not sufficient** for
cubecloud's policy hook. The hook is per-session, not per-home:

- Session identity reaches the hook through **environment**, not the payload:
  `hermes_policy_hook.py:41` reads `_OMNIGENT_SESSION_ID`, and line 43 fails
  open when it is empty.
- Hermes *does* put `session_id` in the stdin payload
  (`agent/shell_hooks/wire.py:39`), but this hook never reads it — it uses env
  only.
- cubecloud therefore cannot register a static command. It writes a
  per-session wrapper, `HERMES_HOME/omnigent-policy-hook.sh`, whose
  `policy_hook_wrapper_script(server_url, session_id, hook_script_path)` bakes
  that session's id plus a one-shot auth token, and registers *that* file as
  the hook command (`hermes_native_bridge.py:343-361`). The wrapper is
  `chmod 0o700` because it carries the secret.

Consequence: a hook registered statically in `/opt/data/config.yaml` would run
with no `_OMNIGENT_SESSION_ID`, take the fail-open branch, and permit every
tool call while appearing to be installed. That is worse than no hook, because
`hermes doctor` would show one configured.

Reachability is not the blocker: the gateway container reaches the policy
server (`curl http://host.docker.internal:6767/health` → `200`). The blocker is
that one `HERMES_HOME` serves many Omnigent sessions, so a single hook command
cannot know which session a turn belongs to.

### 4b. What this means for the recommendation

The split still holds, but the "register one hook and cover both paths" step
is only viable for a hook that is **session-agnostic** (for example a
deny-list on tool names, or a static command allow-list). For cubecloud's
server-side `PHASE_TOOL_CALL` policy — the one that actually knows about
approvals and per-session state — enforcement has to stay where the session
lives, which is the harness, not the shared gateway home.

So:

- **Session-agnostic guard** (static allow/deny): register in
  `data/config.yaml` with `hooks_auto_accept: true`. Covers 8642 and CLI.
- **Session-scoped policy**: keep on the cubecloud harness path (per-session
  `HERMES_HOME`), which is what the existing `hermes_executor` and
  `hermes_native_bridge` already do.
- **Do not** register cubecloud's wrapper statically — it would fail open.

This is the honest version of the earlier claim: the API path has the hook
*mechanism*, but the specific policy cubecloud wants cannot simply be moved
into the gateway's config, because it needs a per-session credential the
gateway home does not have.

## 5. Pending compose decision (not applied)

`HERMES_HOST_PORT=18642` in `deploy/docker/.env` and the `hermes-gateway`
service in the quickstart/all-in-one compose files are inert under the active
override. Two options:

- **Leave them** and add a comment marking them as unused under
  `docker-compose.override.yml`. Cheapest; keeps the all-in-one lane working for
  anyone not using the override.
- **Delete `HERMES_HOST_PORT`** and its comment. Correct but breaks the
  all-in-one lane's port mapping default for a fresh checkout without the
  override.

Recommendation: comment, do not delete. The all-in-one lane is a documented,
supported path and this stack simply opts out of it.

## 6. Verification commands

```bash
# no hermes image runs in the cubecloud stack
docker compose -f deploy/docker/docker-compose.quickstart.yaml \
  -f deploy/docker/docker-compose.override.yml \
  -f deploy/docker/docker-compose.asr.yml config --images | grep -c hermes   # -> 0

# the deployed config resolves the compression provider
docker exec hermes-gateway sh -c 'hermes doctor 2>&1 | grep -ci "compression.*does not resolve"'  # -> 0

# the gateway's listeners before/after the webapp move
docker exec hermes-gateway python -c "print(open('/proc/net/tcp').read().count(':2192'))"  # 8642 = 0x21c2

# cubecloud sees the gateway
curl -s http://127.0.0.1:6767/v1/stack/status | python -m json.tool | head -5
```

## 7. Open item, unrelated but surfaced

`session_reset.mode: both is no longer applied` remains in `hermes doctor`.
Upstream wants `hermes plugins install hermes-session-reset-policy` to keep
idle/daily resets. Not part of this question; recording it so it is not lost.
