# Correction: there is ONE Hermes, not two (2026-12-01)

**This supersedes the "duplicate deployment" framing in
[010](010-moa-provider-switch.md) and [011](011-hermes-stack-disappeared.md).**
Those documents called `cubecloud-agent-full-hermes-gateway-1` a duplicate that
was competing with this repo's stack. It was not. The topology is the opposite,
and I had it backwards.

---

## The actual architecture

`hermes-agent` (this repo) owns **the one** Hermes instance. `cubecloud-agent` is
a *consumer* that dials it. Confirmed from the local override it actually runs
(`D:\users\joeyzh\github-pr\cubecloud-agent\deploy\docker\docker-compose.override.yml`):

```yaml
services:
  # Drop compose-internal hermes-gateway + ollama — external instances exist.
  hermes-gateway:
    !reset null
  ollama:
    !reset null

  cubecloud-agent-server:
    environment:
      HERMES_BASE_URL:  "http://host.docker.internal:${EXISTING_HERMES_PORT:-8642}/v1"
      HERMES_VOICE_URL: "http://host.docker.internal:${EXISTING_HERMES_PORT:-8642}"
      OLLAMA_BASE_URL:  "http://host.docker.internal:${EXISTING_OLLAMA_PORT:-11434}"
      QWEN_TTS_URL:     "http://host.docker.internal:${HOST_QWENTTS_WRAPPER_PORT:-8890}"
```

Its own header says it: *"reuses the external Hermes gateway compose project
(hermes-agent) on host :8642"*.

Live confirmation — `cubecloud-agent-server` now resolves both of this stack's
routes:

| From `cubecloud-agent-full-cubecloud-agent-server-1` | Result |
|---|---|
| `GET http://host.docker.internal:8642/v1/models` | **200** |
| `GET http://host.docker.internal:8642/health` | **200** |
| `POST /v1/chat/completions` | **200**, content `WIRED-OK` |
| `POST /v1/audio/speech` | **200**, 12,240 bytes, `audio/mpeg` |

So upgrading this repo's `hermes-agent` is *the* way the cubecloud voice +
inference pipeline gets upgraded. There is nothing to unify — it already is one
Hermes.

## Why the container I found was the wrong one

At the time of the investigation, `cubecloud-agent-full` was running with
`docker-compose.quickstart.yaml` + `docker-compose.asr.yml` — i.e. **without** the
host-reuse override. In that configuration its compose file defines its own
`hermes-gateway` service (same fork image, own `/opt/data`), publishing
`8642:8642`. That is what held the port, and that is the config that has now been
replaced by the override.

Two facts were true and I over-generalised from them:

* a second Hermes *container* existed, and it did hold host `:8642`;
* it was transient — a compose configuration, not a second deployment to keep.

## What this session did that was wrong, and how it was undone

| Action | Status |
|---|---|
| `docker update --restart=no cubecloud-agent-full-hermes-gateway-1` | **reverted** → `unless-stopped` |
| `docker stop cubecloud-agent-full-hermes-gateway-1` | moot: compose recreated the project under the override, which no longer defines the service |
| Assumed `hermes-gateway` inside the cubecloud network was a rival | **wrong** — it was a compose-internal copy; the override removes it so the external one is used |

No data was lost in any of it: this stack's `data/` (state.db, 16 sessions, 36
skills), its volumes, and its network were untouched throughout.

## One real bug found along the way

My own probe on `cubecloud-agent-full-hermes-gateway-1` was killed mid-turn by a
Docker Desktop restart, which fenced that turn as `unknown_execution` and left the
session paused:

```
WARNING gateway.session_authority: Session api-6e6190a7ba1ad610 paused: unknown_execution at _claim_next:1144
POST … → HTTP 409 {"error": {"code": "unknown_execution"}}
```

That is upstream's crash-safety design working as intended (`session_authority.py:1144`
refuses to replay input whose earlier attempt may have executed). The sanctioned
recovery is:

```bash
hermes sessions discard <session-id> --yes     # "Acknowledge turns lost in a gateway crash"
```

I discarded only that one session — **my own test artifact**, titled
"reply with exactly WIRED-OK". The user's real sessions (10–18 hours old) were not
touched.

Worth knowing: any gateway container killed mid-turn leaves this state, and every
later request on that session returns 409 until the turn is acknowledged. The
`/v1/responses` path also reports it as `unknown_execution` at
`api_server_openai_routes.py:1362`.

## Current state

| | |
|---|---|
| `hermes-agent` stack | 3/3 healthy, `sha256:a816ec5f…`, `v0.23.5+106.g8421742` |
| host `:8642` | owned by `hermes-gateway` (this repo) |
| `cubecloud-agent-full` | running, no `hermes-gateway` service (dropped by its override) |
| inference | `http://host.docker.internal:8642/v1` → `WIRED-OK` |
| voice | `http://host.docker.internal:8642` → TTS 200 `audio/mpeg` |
| MOA fix | present in the serving image (`_base_url_reusable_for_bare_custom` → True) |
| this stack's data | state.db 21,614,592 B, 16 sessions, 36 skills |

## If the cubecloud project is ever brought up *without* the override

It will define and start its own `hermes-gateway` on `8642` again and take the port
back from this stack. The override is the thing that makes the single-Hermes
topology true, so keep it as `docker-compose.override.yml` (compose auto-loads it)
or pass `-f docker-compose.override.yaml` explicitly.

If the cubecloud service ever needs to point somewhere other than this stack, set
`EXISTING_HERMES_PORT` in that project's `.env` instead of starting a second
Hermes.
