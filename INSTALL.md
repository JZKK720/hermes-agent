# Hermes-Agent — Installation Guide

Deploy the JZKK720/hermes-agent fork with Ollama, PostgreSQL, and WeChat personal-account chat using Docker Compose.

## Prerequisites

| Requirement                | Install                             |
| -------------------------- | ----------------------------------- |
| Docker + Docker Compose v2 | https://docs.docker.com/get-docker/ |
| Git                        | https://git-scm.com/                |
| Ollama                     | https://ollama.com/                 |

### Pull the default model

```bash
ollama pull nemotron-3.5-lightning:30b-a3b
ollama pull qwen3.8:27b          # vision model for image analysis
```

To use a different model, follow the [Change the model](#change-the-model) section after install.

---

## Quick Install (one command)

### Linux / macOS / WSL / Git Bash

```bash
curl -fsSL https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.sh | bash
```

The script clones the repo, seeds `data/.env`, and recreates all services from
the fork's GHCR-published
`ghcr.io/jzkk720/hermes-agent:v1.1.1-215.g973cb73@sha256:d69fc2fb1d4aa9717e1315cc37875c003e18b2b0305527c5713a2017d924e9ec`
image pin with `docker-compose.upstream.yml`. Every `up` runs the one-shot
`security-migrate` service first and starts web/gateway only after that service
has generated or validated the deployment credentials and migrated persisted
security state successfully.

### Windows PowerShell

```powershell
irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex
```

The native installer uses `docker-compose.windows.yml`. Its one authoritative
persistent directory is `%USERPROFILE%\.hermes`: Compose, the credential
generator, the security migration, and the running containers all read the same
`.env` and runtime data. An existing `%USERPROFILE%\.hermes` directory is never
replaced. If only an older repository-local `data/.env` exists, the installer
imports it into `%USERPROFILE%\.hermes` before enforcing canonical values.

For a piped install with custom parameters, create a scriptblock rather than
passing parameters to `Invoke-Expression`:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1))) `
  -InstallDir C:\hermes
```

Drive-rooted and UNC `-InstallDir` values are resolved without re-rooting them
under the current directory.

Routine updates on an existing machine stay pinned to the fork's GHCR image:

```bash
git pull origin main
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

On Windows:

```powershell
docker compose -f docker-compose.windows.yml up -d --pull always --force-recreate --remove-orphans
```

Those Compose commands automatically run `security-migrate` before any
long-lived service. If migration or validation fails, Compose does not start
the web or gateway containers.

**Explicit mutable override only:** to intentionally test the moving upstream Docker Hub tag, set `HERMES_FORK_IMAGE=docker.io/nousresearch/hermes-agent:latest` before running compose. Leave the variable unset for the immutable fork default.

---

## Manual Install

### 1. Clone the fork

```bash
git clone https://github.com/JZKK720/hermes-agent.git
cd hermes-agent
```

### 2. Create the data directory and env file

```bash
mkdir -p data
cp docker/hermes-env.example data/.env
```

Edit `data/.env` if needed (see [Configuration](#configuration) below). For a plain Ollama setup no changes are required.

For a direct native-Windows install, use one PowerShell data directory instead:

```powershell
$DataDir = Join-Path $env:USERPROFILE '.hermes'
powershell -NoProfile -ExecutionPolicy Bypass -File docker\generate-secrets.ps1 -DataDir $DataDir
```

Do not invoke the migration script as a separate launch step. The
`security-migrate` Compose service mounts the same directory and runs before
`gateway` and `dashboard`.

If a pre-migration Windows installation has only repository-local `data\` state
and `%USERPROFILE%\.hermes` does not yet exist, create the canonical directory
and copy that state before running the generator:

```powershell
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Copy-Item .\data\* $DataDir -Recurse -Force
```

If `%USERPROFILE%\.hermes` already exists, leave it authoritative. The
installers import only a missing legacy `.env` into that established directory;
do not merge a stale repository copy over it.

### 3. Start all services

```bash
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This keeps the local `data/.env`, `data/config.yaml`, sessions, memories, and PostgreSQL data while pulling the fork's GHCR-published immutable image pin. Use this pulled-image compose path for routine refreshes on this fork; do not switch the machine to a fork-owned build lane for normal updates.

On native Windows:

```powershell
docker compose -f docker-compose.windows.yml up -d --pull always --force-recreate --remove-orphans
```

The Windows lane intentionally has the `gateway` and `dashboard` services only;
the repository/upstream lane retains the PostgreSQL service. Both native
Compose lanes enforce the migration dependency on every `up`, including a
targeted start such as `up -d gateway`.

### Voice runtime note

The supported Docker lane still runs the published GHCR Hermes image.
Voice provider choice, default voice selection, and optional voice backends are layered at runtime through `data/config.yaml` and the startup/lazy-install path.
`Qwen3-TTS` remains a separate host-side sidecar, not a service baked into the container image.

---

## Services

This table and the commands that name `hermes-web` / `hermes-gateway` describe
the repository/upstream lane. The native Windows lane publishes only the
dashboard on loopback and uses the `dashboard` / `gateway` service names.

| Service        | URL                   | Description                                                                                                                         |
| -------------- | --------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Hermes Web UI  | http://127.0.0.1:9119 | Chat interface                                                                                                                      |
| Hermes API     | http://127.0.0.1:8642 | OpenAI-compatible `/v1` API and gateway `/health`; enable with `API_SERVER_KEY`                                                     |
| Webhook listener | 127.0.0.1:8644      | Host mapping is present, but the webhook platform is inactive until enabled                                                        |
| WeChat gateway | outbound only         | `hermes-gateway` runs the `weixin` (WeChat personal) adapter with outbound long-poll to Tencent iLink; WeChat has no separate HTTP port. |
| PostgreSQL     | 127.0.0.1:5433        | Internal database (host port 5433)                                                                                                  |

The default gateway host mappings are `127.0.0.1:8642:8642` and
`127.0.0.1:8644:8644`. The first serves the API when enabled; the second is
mapped in advance but the webhook platform remains inactive until enabled.
Publishing either gateway port on all host interfaces is explicit opt-in only.

### Connect WeChat (one-shot)

The `hermes gateway setup` subcommand does **not** accept a platform argument — it opens an interactive menu. From the menu, pick `Weixin / WeChat` (item **13** in the default list).

```bash
docker compose -f docker-compose.upstream.yml run --rm hermes-gateway \
    hermes gateway setup
```

When prompted `Select [1-27] (27):`, type `13` and press Enter.

The wizard prints an ASCII QR code in the terminal. Scan it with the WeChat app on your phone (Settings → Plugins → search "iLink Bot" if not visible), confirm in WeChat, and the wizard saves credentials to `data/weixin/accounts/<account_id>.json` automatically.

Then bring the gateway up:

```bash
docker compose -f docker-compose.upstream.yml up -d hermes-gateway
```

You only need to run the wizard once per WeChat account. To re-bind a different account, repeat the command and the wizard will save a separate JSON file.

### Interactive CLI

```bash
docker exec -it hermes-web hermes
```

### Useful commands

```bash
docker compose -f docker-compose.upstream.yml logs -f                                                # stream logs from all services
docker compose -f docker-compose.upstream.yml logs -f hermes-web                                     # web UI logs only
docker compose -f docker-compose.upstream.yml logs -f hermes-gateway                                 # WeChat gateway logs only
docker compose -f docker-compose.upstream.yml down                                                   # stop all services
docker compose -f docker-compose.upstream.yml down -v                                                # stop + delete volumes (resets data!)
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans # start or refresh from the fork GHCR image
```

### Smoke test

```bash
docker compose ps
curl -fsS http://127.0.0.1:9119/api/status
```

The web UI healthcheck on `:9119` is the primary smoke signal. The WeChat
adapter itself has no separate public HTTP port — verify it with
`docker compose logs hermes-gateway` and look for a successful iLink
`getupdates` long-poll connection.

---

## Configuration

### Active `.env` — secrets (never committed to git)

The repository/upstream lane uses `data/.env`. The native Windows lane uses
`%USERPROFILE%\.hermes\.env`; all Compose services in that lane mount the same
directory at `/opt/data`.

| Variable                              | Purpose                                                            | Required                    |
| ------------------------------------- | ------------------------------------------------------------------ | --------------------------- |
| `POSTGRES_PASSWORD`                   | PostgreSQL container password (matches compose default `changeme`) | No — defaults to `changeme` |
| `TELEGRAM_BOT_TOKEN`                  | Telegram gateway                                                   | Optional                    |
| `DISCORD_BOT_TOKEN`                   | Discord gateway                                                    | Optional                    |
| `SLACK_BOT_TOKEN` / `SLACK_APP_TOKEN` | Slack gateway                                                      | Optional                    |
| `EXA_API_KEY`                         | AI-native web search                                               | Optional                    |

WeChat personal accounts (`weixin`) do not use tokens — credentials are obtained
via the QR wizard and saved below the active data directory at
`weixin/accounts/`.

> **Weixin "Session expired" fix:** If the gateway logs `Session expired; pausing for 10 minutes`, check the active `.env` for a wrong `WEIXIN_BASE_URL=https://ilinkai.wechat.com` (missing `.qq.com`). The correct URL is `https://ilinkai.weixin.qq.com`. The migration rewrites this policy in the active state directory and the config template also pins it:
>
> ```bash
> docker compose -f docker-compose.upstream.yml up -d \
>   --pull always --force-recreate --remove-orphans
> ```
>
> This runs the pinned `security-migrate` service, canonicalizes the Weixin
> env/config values, and recreates the gateway only after preflight succeeds.

### Active `config.yaml` — runtime settings

It is auto-created at `data/config.yaml` for the repository/upstream lane and
`%USERPROFILE%\.hermes\config.yaml` for native Windows. Edit the active file
directly; no rebuild is needed, and changes take effect on the next container
restart.

### Change the model

Edit `data/config.yaml`:

```yaml
model:
  default: 'llama3.3:70b' # any model pulled in Ollama
  context_length: 131072
```

Then restart the containers:

```bash
docker compose -f docker-compose.upstream.yml up -d --force-recreate hermes-web hermes-gateway
```

---

## Keeping Up to Date

### Pull your own fork changes

```bash
git pull origin main
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This is the normal update path for this fork. Regular refreshes stay pinned to
the published fork GHCR image through the wrapper; do not treat
`upstream/main` merges as part of the routine local update flow for this
machine.

### Refresh containers from the pinned fork image

```bash
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This updates the Hermes containers from the immutable fork GHCR image while
keeping your local `data/.env`, `data/config.yaml`, sessions, and other
persisted runtime data.

## Troubleshooting

### Web UI not reachable

```bash
docker compose ps              # check service state
docker compose logs hermes-web # read startup output
```

### Model calls fail / "unknown provider"

Ensure Ollama is running on the host and the model is pulled:

```bash
ollama list
ollama pull nemotron-3.5-lightning:30b-a3b
```

Check `data/config.yaml` has `provider: "custom"` (not `"ollama"`).

### `hermes-web` and `hermes-gateway` drift to different image digests

Recreate both services together so the dashboard and gateway stay on the same
pinned fork image:

```bash
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

### Pull fails resolving the pinned fork image

The default reference is `ghcr.io/jzkk720/hermes-agent:v1.1.1-215.g973cb73@sha256:d69fc2fb1d4aa9717e1315cc37875c003e18b2b0305527c5713a2017d924e9ec`. The fork publishes its own image (with OpenAI `/v1/audio/*` voice routes and fork patches) to GHCR via the `fork-ghcr-publish.yml` workflow. If Docker reports a timeout or `failed to do request: Head ...`, treat it as a GHCR connectivity or auth problem on the machine.

```bash
docker login ghcr.io
docker pull ghcr.io/jzkk720/hermes-agent:v1.1.1-215.g973cb73@sha256:d69fc2fb1d4aa9717e1315cc37875c003e18b2b0305527c5713a2017d924e9ec
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

### `8644` does not respond

The stack already maps `127.0.0.1:8644:8644`, but the webhook platform is
inactive by default, so a mapped port does not by itself provide a listener.
Set `platforms.webhook.enabled: true` in `data/config.yaml`, then recreate the
gateway. Publishing `8644` on all host interfaces is a separate, explicit
opt-in; keep the loopback mapping unless remote webhook delivery is required.

### Reset everything (start fresh)

```bash
docker compose down -v   # removes named volumes (including postgres_data — all DB rows gone)
rm -rf data/             # removes persisted data (config, sessions, memories, weixin/accounts)
bash docker/generate-secrets.sh
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

On native Windows, remove only the intended state after stopping the stack,
rerun `docker\generate-secrets.ps1 -DataDir $env:USERPROFILE\.hermes`, then use
the `docker-compose.windows.yml up` command above. In either lane, do not use a
bare container `restart` as a replacement for the Compose preflight.

---

## Ports Reference

| Port (host) | Port (container) | Service                                                                                       |
| ----------- | ---------------- | --------------------------------------------------------------------------------------------- |
| 127.0.0.1:9119 | 9119             | Hermes Web UI (dashboard)                                                                     |
| 127.0.0.1:8642 | 8642             | API server (OpenAI-compatible `/v1` endpoint) + gateway `/health` — enable via `API_SERVER_KEY` in `data/.env` |
| 127.0.0.1:8644 | 8644             | Webhook mapping is present but inactive until enabled in `data/config.yaml` under `platforms.webhook` |
| 127.0.0.1:5433 | 5432             | PostgreSQL                                                                                    |

> **WeChat (weixin) gateway**: uses outbound long-poll to Tencent iLink — no inbound host port needed.
> **API server**: disabled by default. Set `API_SERVER_KEY` in `data/.env` to enable the OpenAI-compatible endpoint at `http://localhost:8642/v1`. See `.github/instructions/api-gateway-ports.instructions.md` for full configuration details.
> **Host publication**: `127.0.0.1:8642:8642` and `127.0.0.1:8644:8644` are the defaults. Do not change them to all-interface publication unless remote access is an explicit requirement with matching authentication and network controls.
