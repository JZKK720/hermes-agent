# MOA / Models / BYOK configuration — root causes (2026-11-30)

Status: **both root causes fixed and deployed** on `main` @ `8421742dba`,
image `sha256:a816ec5f…` (stamp `0.23.5+106.g8421742`).

Symptom reported: after the v0.23.5 upgrade, "MoA, models API and BYOK are not working".
Two independent causes were found. Only the first is a code defect.

---

## Root cause 1 — selecting MoA stranded the custom endpoint (fixed)

### What the user does

Model picker → **Mixture of Agents**. That writes the virtual route shape:

```yaml
model:
  provider: moa
  default: default
  base_url: moa://local      # written by the assignment
  api_mode: chat_completions
```

### Why it breaks

`moa://local` is a **fictional sentinel** that nothing dials:

- `hermes_cli/providers.py:29` — `"moa": HermesOverlay(auth_type="virtual", base_url_override="moa://local")`
- `hermes_cli/runtime_provider.py:1174` — `_resolve_requested_shortcuts` returns the sentinel
  from the **requested name alone**; the MoA runtime never reads `model.base_url`.

So persisting it is pure data loss: it overwrites the endpoint the MoA presets themselves
point at (`http://host.docker.internal:11434/v1`).

The next pick back to **Custom** then has nothing to fall back on and dies with:

```
Unknown provider 'custom'. Check 'hermes model' for available providers,
or define it in config.yaml under 'providers:'
```

The existing fallback cannot rescue it either. `_config_base_url_trustworthy_for_bare_custom`
keys off `model.provider`, and `moa` resolves to neither `custom` nor a local-server alias
(`_resolves_to_custom("moa") is False`), so **even a preserved URL was rejected** whenever it
was not loopback — including `host.docker.internal`, the Docker Desktop default. Loopback
(`127.0.0.1`) happened to pass, which is why this is easy to miss.

### Proof it is upstream's bug, not a fork patch

Reproduced against the image with the fork patch bypassed — pristine `v0.23.5` fails
identically. The fork's 12-line bare-custom fallback in `model_assignment.py` is unrelated.

### The fix (`8421742dba`)

One predicate, `_base_url_reusable_for_bare_custom`, used on both sides:

| Side | Before | After |
|---|---|---|
| write — `apply_main_model_assignment` | persisted `moa://local`, destroying the endpoint | keeps the last real `base_url` when the target is a **virtual** overlay (the runtime ignores it) |
| read — `validated_main_model_selection` | rejected the preserved URL under `provider: moa` | adopts it, because a virtual overlay's stored URL was never *its* URL |

The #14676 hijack protection is untouched: a **real** provider's stale URL still fails both
branches. Verified in the image — `provider=openai` + `https://openrouter.ai/api/v1` is still
refused, while `provider=moa` + the Ollama URL round-trips.

Tests: `tests/hermes_cli/test_moa_provider_switch.py` (3 new, proven red before the fix).
279 existing model/endpoint tests still pass.

### What was NOT broken

Confirmed working on the deployed stack, so these are not the cause:

| Surface | Evidence |
|---|---|
| MOA read/write API | `GET /api/model/moa` returns the preset; `validate_moa_payload` → no problems |
| MOA execution | `hermes chat -q "/moa …"` → both references ran, aggregator answered |
| model discovery | `/api/model/options` lists all 9 Ollama models + the `moa` virtual provider, `is_current` correct |
| model info | `/api/model/info` → correct provider/model/context |
| provider endpoints | `GET /api/providers/custom-endpoints` → the custom endpoint row |
| agent runtime | `hermes chat -q` → real completion |
| OpenAI API | `/v1/chat/completions` + `/v1/audio/speech` → both 200 |

### BYOK — by design, not broken

`POST /api/model/set` accepts `api_key`, but the **web** `ModelAssignmentRequest` type has no
`api_key` field — in pristine `v0.23.5` either. Provider keys are entered on the **Env page**
(`/api/config/env`, the `*_API_KEY` / `*_TOKEN` rows), not the picker. That is upstream's
intended flow; nothing to fix.

---

## Root cause 2 — two deployments fighting over `:8642` (environment, not code)

Not a code defect, but it made the first one much harder to see and is worth recording.

| | |
|---|---|
| Owner of `:8642` when found | `cubecloud-agent-full-hermes-gateway-1` |
| Compose project | `cubecloud-agent-full` — a **different** repo: `D:\users\joeyzh\github-pr\cubecloud-agent\deploy\docker\docker-compose.quickstart.yaml` (+ `asr.yml`) |
| Image | `ghcr.io/jzkk720/hermes-agent` — the **same fork image** this repo publishes |
| State | own named volume `cubecloud-agent-full_hermes-data`, **0 sessions**, 0 chats |
| Effect | this repo's `hermes-gateway` could not bind `8642`; the second deployment answered the API port instead |

`:9119` was never affected — only this stack publishes it, and `hermes-web` reaches its own
gateway by container name internally.

### Current resolution (reversible)

```bash
docker stop cubecloud-agent-full-hermes-gateway-1
```

Only that container was stopped. Its data volume and every other container in that project
were left alone.

**Restore it** (it will re-conflict on 8642 — stop this repo's gateway first):

```bash
docker start cubecloud-agent-full-hermes-gateway-1
```

### Durable options (pick one)

1. **Give them separate ports.** `cubecloud-agent` is a different repo; change its
   `hermes-gateway` port mapping (e.g. `8643:8642`) in
   `deploy/docker/docker-compose.quickstart.yaml`. Both deployments then run permanently.
2. **Drop the duplicate.** `cubecloud-agent-full` runs the same Hermes image with its own
   `/opt/data`; if it is only there for the ASR/TTS/workspace sidecars, remove the
   `hermes-gateway` service from that compose file so this repo owns Hermes.
3. **Keep stopping whichever is not in use.** Works, but it is the same conflict every restart
   and the reason the first diagnosis took longer than it should have.

Also note: a host-level `docker stop` hit several projects at once during this session
(including `cubecloud-agent-full-ollama-1`, which the custom endpoint depends on). That is
unrelated to this fix — just restart order to keep in mind: **ollama → hermes**.

---

## Verification after deploying

```bash
docker compose -f docker-compose.upstream.yml ps          # 3/3 healthy
docker exec hermes-gateway hermes --version               # v0.23.5+106.g8421742
curl -s -o /dev/null -w '%{http_code}\n' --noproxy '*' http://127.0.0.1:9119/api/status   # 200
curl -s -o /dev/null -w '%{http_code}\n' --noproxy '*' http://127.0.0.1:8642/health       # 200
docker exec hermes-gateway sh -c 'hermes moa list'        # presets intact
```

Then in the dashboard: **Models → Mixture of Agents → save**, then **Models → Custom →
the Ollama model → save**. Before the fix the second save returned
`400 Unknown provider 'custom'`; it now succeeds and leaves
`base_url: http://host.docker.internal:11434/v1` on disk.

Rollback: `.env` → `sha256:2f14c2ca…` (previous), then `up -d --force-recreate`.
Config backups from this session: `data/config.yaml.bak-pre-moafix`,
`data/config.yaml.bak-moatest`, `data/config.yaml.bak-20261130-sync54`.
