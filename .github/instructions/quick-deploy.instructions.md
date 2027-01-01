---
description: "Use when the user asks to install, deploy, or spin up the Hermes stack on a new machine from the fork. Provides the canonical one-liner and post-install WeChat onboarding steps so the local agent can execute the deployment without manual lookup."
name: "Quick Deploy from Fork"
applyTo:
  - "docker/deploy.sh"
  - "docker/deploy.ps1"
  - "docker/deploy-noclone.ps1"
  - "docker-compose.upstream.yml"
  - "docker-compose.windows.yml"
  - "INSTALL.md"
---

# Quick Deploy from Fork

This fork's canonical deployment path is the fork's published GHCR image
(`ghcr.io/jzkk720/hermes-agent:v1.1.1-215.g973cb73@sha256:d69fc2fb1d4aa9717e1315cc37875c003e18b2b0305527c5713a2017d924e9ec`) — built from the fork's source
(upstream + OpenAI `/v1/audio/*` voice routes and fork patches) via the
`fork-ghcr-publish.yml` GitHub Actions workflow.
The pin is the default after checkout; `HERMES_FORK_IMAGE` is for explicit
override testing only, and a mutable `latest` tag must never be described as
the routine deployment target.
Do **not** use `docker compose up -d --build` for routine installs — that builds
from local source and is only for testing fork code changes.

## One-liner (fresh machine)

### Linux / macOS / WSL / Git Bash

```bash
curl -fsSL https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.sh | bash
```

### Windows PowerShell (native, no clone)

```powershell
irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex
```

Downloads the Windows Compose lane plus the deployment templates (no
`git clone`), then creates `%USERPROFILE%\.hermes\.env`, runs the persisted-state
migration against that same directory, and recreates the stack from the fork's
GHCR image. Override the code download directory with `-InstallDir C:\hermes`;
runtime state remains in `%USERPROFILE%\.hermes`. To pass custom parameters
through a piped download, invoke a scriptblock:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1))) `
  -InstallDir C:\hermes
```

### Windows PowerShell (native, full clone)

```powershell
irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.ps1 | iex
```

Prerequisites on the target machine:
- Docker + Docker Compose v2 (Docker Desktop on Windows)
- Ollama running on host port 11434 with a model pulled:
  ```bash
  ollama pull nemotron-3.5-lightning:30b-a3b
  ollama pull qwen3.8:27b          # vision model for image analysis
  ```

## What the deploy script does

The deployers use one authoritative state path per lane:

1. `deploy.sh` uses repository-local `data/` with `docker-compose.upstream.yml`.
2. Native PowerShell uses `%USERPROFILE%\.hermes` with
   `docker-compose.windows.yml`; it does not activate a second repository
   `data/.env`.
3. Each lane generates canonical credentials, rewrites the owned policy keys,
   and migrates persisted config before Compose starts. Direct `compose up`
   repeats the same effective-state preflight through the one-shot
   `security-migrate` service and refuses to launch web/gateway on failure.
4. Existing Windows state is preserved. If `%USERPROFILE%\.hermes\.env` is
   absent, a legacy repository `data\.env` is imported before generation.
5. Compose renders and starts the digest-pinned fork image.

## Post-install: connect WeChat

Run the terminal QR wizard (no browser QR button exists in this fork):

```bash
docker compose -f docker-compose.upstream.yml run --rm hermes-gateway hermes gateway setup
```

Pick **Weixin / WeChat** in the menu and scan the ASCII QR code with the WeChat
phone app. Credentials are saved to `data/.env` and `data/weixin/accounts/`.
Then run `docker compose -f docker-compose.upstream.yml up -d --force-recreate hermes-gateway`.

## Routine updates (existing machine)

```bash
cd hermes-agent
git pull origin main
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This preserves `data/.env`, `data/config.yaml`, sessions, memories, and the
PostgreSQL volume on the repository lane while refreshing the immutable fork
GHCR image. On native Windows, update
`docker-compose.windows.yml`; its persistent state remains entirely under
`%USERPROFILE%\.hermes`.

## Services after deploy

The full service/port table is for the repository/upstream lane. Native Windows
publishes only the dashboard on `127.0.0.1:9119` and uses the Compose services
`dashboard` and `gateway`; it intentionally has no PostgreSQL service.

| Service | URL / Port | Notes |
|---------|-----------|-------|
| Hermes Web UI | `http://127.0.0.1:9119` | Dashboard + chat |
| Hermes API server | `http://127.0.0.1:8642` | OpenAI-compatible `/v1` endpoint and gateway `/health`; enable with `API_SERVER_KEY` |
| Webhook listener | `127.0.0.1:8644` | Mapping is present, but the webhook platform is inactive until enabled |
| WeChat gateway | outbound only | Long-poll to Tencent iLink; no separate WeChat HTTP port |
| PostgreSQL | `127.0.0.1:5433` | Internal database |

The default host mappings for the gateway are
`127.0.0.1:8642:8642` and `127.0.0.1:8644:8644`. Publishing either port on
all host interfaces is an explicit, security-sensitive opt-in.

## Smoke test

```bash
docker compose ps
curl -s http://127.0.0.1:9119/api/status | head -5
```

The repository lane should show all three containers healthy. The native
Windows lane should show the two containers it defines.