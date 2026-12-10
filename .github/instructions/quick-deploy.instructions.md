---
description: "Use when the user asks to install, deploy, or spin up the Hermes stack on a new machine from the fork. Provides the canonical one-liner and post-install WeChat onboarding steps so the local agent can execute the deployment without manual lookup."
name: "Quick Deploy from Fork"
applyTo:
  - "docker/deploy.sh"
  - "docker-compose.upstream.yml"
  - "INSTALL.md"
---

# Quick Deploy from Fork

This fork's canonical deployment path is the fork's published GHCR image
(`ghcr.io/jzkk720/hermes-agent:sha-251d267@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a`) — built from the fork's source
(upstream + Weixin QR onboarding + dashboard auth) via the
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

Downloads only `docker-compose.upstream.yml` and `docker/hermes-config.yaml`
(no `git clone`). Creates `data/.env` from the remote template, then pulls and
recreates the stack from the fork's GHCR image. Override the install directory
with `-InstallDir C:\hermes` (passed via `iex` by wrapping in a scriptblock).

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

Both `deploy.sh` (bash) and `deploy.ps1` (PowerShell) perform the same steps:

1. Clones `JZKK720/hermes-agent` (skipped if already cloned)
2. Creates `data/` and seeds `data/.env` from `docker/hermes-env.example`
3. Pins the weixin `base_url` in `data/config.yaml` (if present, prevents stale-session errors)
4. Runs `docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans`

## Post-install: connect WeChat

Open `http://localhost:9119` in a browser → **Channels** page → click
**"Set up with QR"** on the WeChat card → scan the QR with the WeChat phone app →
confirm. Credentials are saved automatically; the gateway restarts.

No terminal, CLI, or TTY required — the web QR onboarding flow handles everything.

## Routine updates (existing machine)

```bash
cd hermes-agent
git pull origin main
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This preserves `data/.env`, `data/config.yaml`, sessions, memories, and the
PostgreSQL volume while refreshing the immutable fork GHCR image.

## Services after deploy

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

All three containers should show `(healthy)`.