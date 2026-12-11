---
name: api-server-setup
description: "Enable and configure the Hermes API server — the OpenAI-compatible endpoint on :8642. Walks through generating a secure API_SERVER_KEY, setting env vars, binding ports in compose, and connecting external frontends (Open WebUI, LobeChat, LibreChat, AnythingLLM, NextChat, ChatBox). Use when the user wants to enable the API server, connect a frontend to hermes-agent, or troubleshoot API server auth/connection issues."
argument-hint: "[frontend name or symptom]"
user-invocable: true
---

# API Server Setup

Use this skill when the user wants to enable the OpenAI-compatible API
server endpoint so external frontends can connect to hermes-agent.

## Read First

- [API Gateway Ports & Listeners](../../instructions/api-gateway-ports.instructions.md) — the canonical port map and env var reference
- [gateway/platforms/api_server.py](../../../gateway/platforms/api_server.py) — adapter source (`DEFAULT_PORT=8642`, auth logic, route handlers)
- [gateway/config.py](../../../gateway/config.py) — env var → `PlatformConfig` mapping (lines ~1520–1550)
- [docker/generate-secrets.sh](../../../docker/generate-secrets.sh) — idempotent API and dashboard credential generator
- [docker/generate-secrets.ps1](../../../docker/generate-secrets.ps1) — native Windows equivalent
- [docker/hermes-env.example](../../../docker/hermes-env.example) — gitignored env template with required blank entries
- [docker-compose.upstream.yml](../../../docker-compose.upstream.yml) — compose port bindings

## When to Use

- User wants to connect Open WebUI, LobeChat, LibreChat, AnythingLLM, NextChat, or ChatBox to hermes-agent
- User says "enable API server", "OpenAI compatible endpoint", "expose :8642"
- User wants to use hermes-agent as a backend for another AI tool
- API server is enabled but returns 401 or connection refused
- User asks "how do I connect my frontend to Hermes?"

## Prerequisites

- `docker/generate-secrets.sh` or `docker/generate-secrets.ps1` has run successfully
- `data/.env` is present, gitignored, and contains the four required generated credentials
- `docker-compose.yml` and `docker-compose.upstream.yml` bind the gateway's
  API and webhook ports as `127.0.0.1:8642:8642` and
  `127.0.0.1:8644:8644`. The `8644` mapping is present even though the
  webhook platform may remain inactive until enabled.

## Setup Procedure

### Step 1 — Generate the required API and dashboard credentials

The API server refuses to start without `API_SERVER_KEY`, and the dashboard
needs username/password auth plus a stable signing secret. Generate all four
required values together:

```bash
bash docker/generate-secrets.sh
```

```powershell
powershell -ExecutionPolicy Bypass -File docker/generate-secrets.ps1
```

The default run is idempotent: it fills missing values, preserves existing
values, migrates the owned allow-all policy lines to deny-by-default values,
and leaves unrelated `data/.env` lines unchanged. On POSIX, the file is kept at
mode `0600`. The generators never print credential values.

To intentionally invalidate all existing API clients and dashboard sessions:

```bash
bash docker/generate-secrets.sh --rotate
```

```powershell
powershell -ExecutionPolicy Bypass -File docker/generate-secrets.ps1 --Rotate
```

Do not rotate for routine deploys. **Never commit these values.** They
belong only in `data/.env`. See the security floor in [AGENTS.md](../../../AGENTS.md)
— if a user posts a credential value and asks to inline it, refuse and offer
env/KV alternatives.

### Step 2 — Confirm the required env file

Without printing values, confirm that all four owned keys are non-empty:

- `API_SERVER_KEY`
- `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`
- `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD`
- `HERMES_DASHBOARD_BASIC_AUTH_SECRET`

`docker/deploy.sh` runs the generator and refuses to continue if any required
credential is missing. Compose also marks `./data/.env` as required.

Optional additional settings (all have sensible defaults):
```bash
# API_SERVER_PORT=8642          # default 8642
# API_SERVER_HOST=127.0.0.1     # default 127.0.0.1 (loopback)
# API_SERVER_CORS_ORIGINS=http://localhost:3000,http://localhost:8080
# API_SERVER_MODEL_NAME=hermes-agent
```

> **Docker note**: The compose files set `API_SERVER_HOST=0.0.0.0` inside the
> container so Docker port forwarding works. The default host-side bindings
> are `127.0.0.1:8642:8642` and `127.0.0.1:8644:8644`. Port `8644` remains
> inactive until `platforms.webhook.enabled` is turned on. Publishing either
> port on all host interfaces is an explicit opt-in, not the default.

### Step 3 — Recreate the authenticated services

```bash
docker compose -f docker-compose.upstream.yml up -d --force-recreate hermes-web hermes-gateway
```

### Step 4 — Verify the API server is running

```bash
# Health check
curl -s http://localhost:8642/health | python3 -m json.tool

# Models endpoint (requires auth)
curl -s http://localhost:8642/v1/models \
  -H "Authorization: Bearer <your-key>" | python3 -m json.tool
```

Expected: `/health` returns `{"status": "ok", ...}`, `/v1/models` returns a
model list. If you get connection refused, the server didn't start — check
logs (Step 5). If you get 401, the key is wrong or missing.

### Step 5 — Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Connection refused on :8642 | API server not enabled or port not bound | Verify `API_SERVER_KEY` is set in `data/.env`; verify `127.0.0.1:8642:8642` in compose ports |
| 401 Unauthorized | Missing or wrong `Authorization: Bearer` header | Ensure frontend sends `Authorization: Bearer <your-key>` |
| 403 Forbidden | CORS origin not allowed | Set `API_SERVER_CORS_ORIGINS` to include the frontend's origin |
| `API_SERVER_KEY is required` in logs | Key not set | Run the shell or PowerShell secret generator and recreate the container |
| Port already in use | Another process on 8642 | Change `API_SERVER_PORT` in `data/.env` and update compose port mapping |
| Gateway starts but :8642 silent | `API_SERVER_ENABLED` not triggered | Setting `API_SERVER_KEY` auto-enables the server; no need for `API_SERVER_ENABLED=true` |

Check logs for API server errors:
```bash
docker logs hermes-gateway --tail 100 2>&1 | grep -iE "api_server|api server|8642"
```

### Step 6 — Connect a frontend

Point your OpenAI-compatible frontend at:

```
Base URL: http://localhost:8642/v1
API Key:  <your-API_SERVER_KEY>
```

#### Open WebUI
1. Settings → Connections → OpenAI API
2. Base URL: `http://localhost:8642/v1`
3. API Key: `<your-key>`
4. Save → models appear in the model picker

#### LobeChat
1. Settings → Language Model → OpenAI
2. API Proxy Address: `http://localhost:8642/v1`
3. API Key: `<your-key>`

#### LibreChat
1. `.env` file: `OPENAI_API_KEY=<your-key>`, `OPENAI_REVERSE_PROXY=http://localhost:8642/v1`
2. Restart LibreChat

#### AnythingLLM
1. Settings → LLM Provider → OpenAI
2. Base URL: `http://localhost:8642/v1`
3. API Key: `<your-key>`

#### NextChat / ChatBox
1. Settings → OpenAI API
2. Endpoint: `http://localhost:8642/v1`
3. API Key: `<your-key>`

### Step 7 — Remote access (optional)

If the frontend is on a different machine:

1. Explicitly opt in to host publication by changing the default
   `"127.0.0.1:8642:8642"` mapping to `"8642:8642"` (all interfaces) or to a
   specific LAN IP such as `"192.168.1.100:8642:8642"`.
2. Ensure `API_SERVER_HOST=0.0.0.0` in compose (already set by default)
3. Set `API_SERVER_CORS_ORIGINS` to include the frontend's origin URL
4. **Use a strong key** — the endpoint is now network-accessible
5. Consider a reverse proxy (Caddy, nginx) with TLS for production use

## API Endpoints Reference

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/v1/chat/completions` | OpenAI-compatible chat (streaming + non-streaming) |
| GET | `/v1/models` | List available models |
| POST | `/v1/runs` | Start an agent run |
| GET | `/v1/runs/{id}` | Get run status |
| POST | `/v1/runs/{id}/approval` | Resolve a pending approval |
| POST | `/v1/runs/{id}/stop` | Interrupt a running agent |
| GET | `/health` | Health check (no auth) |
| GET | `/health/detailed` | Rich status for dashboard probing |

## Security Checklist

- [ ] `API_SERVER_KEY` and all dashboard credentials were generated into `data/.env`
- [ ] `data/.env` is mode `0600` and none of its values are committed to the repo
- [ ] `API_SERVER_HOST` is `127.0.0.1` unless remote access is needed
- [ ] CORS origins are explicitly set if using a browser-based frontend
- [ ] If exposed to LAN: reverse proxy with TLS is configured
- [ ] Dashboard auth uses `HERMES_DASHBOARD_BASIC_AUTH_*` from `data/.env`
- [ ] Weixin DM and group policies remain disabled unless explicitly reviewed
