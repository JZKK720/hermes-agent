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

```bash
curl -fsSL https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.sh | bash
```

The script clones the repo, seeds `data/.env`, and recreates all services from
the fork's GHCR-published
`ghcr.io/jzkk720/hermes-agent:sha-251d267@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a`
image pin with `docker-compose.upstream.yml`.

Routine updates on an existing machine stay pinned to the fork's GHCR image:

```bash
git pull origin main
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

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

### 3. Start all services

```bash
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

This keeps the local `data/.env`, `data/config.yaml`, sessions, memories, and PostgreSQL data while pulling the fork's GHCR-published immutable image pin. Use this pulled-image compose path for routine refreshes on this fork; do not switch the machine to a fork-owned build lane for normal updates.

### Voice runtime note

The supported Docker lane still runs the published GHCR Hermes image.
Voice provider choice, default voice selection, and optional voice backends are layered at runtime through `data/config.yaml` and the startup/lazy-install path.
`Qwen3-TTS` remains a separate host-side sidecar, not a service baked into the container image.

---

## Services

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

### `data/.env` — secrets (never committed to git)

| Variable                              | Purpose                                                            | Required                    |
| ------------------------------------- | ------------------------------------------------------------------ | --------------------------- |
| `POSTGRES_PASSWORD`                   | PostgreSQL container password (matches compose default `changeme`) | No — defaults to `changeme` |
| `TELEGRAM_BOT_TOKEN`                  | Telegram gateway                                                   | Optional                    |
| `DISCORD_BOT_TOKEN`                   | Discord gateway                                                    | Optional                    |
| `SLACK_BOT_TOKEN` / `SLACK_APP_TOKEN` | Slack gateway                                                      | Optional                    |
| `EXA_API_KEY`                         | AI-native web search                                               | Optional                    |

WeChat personal accounts (`weixin`) do not use tokens — credentials are obtained via the QR wizard and saved to `data/weixin/accounts/`.

> **Weixin "Session expired" fix:** If the gateway logs `Session expired; pausing for 10 minutes`, check `data/.env` for a wrong `WEIXIN_BASE_URL=https://ilinkai.wechat.com` (missing `.qq.com`). The correct URL is `https://ilinkai.weixin.qq.com`. To pin it permanently in `data/config.yaml` (wins over any stale env var):
>
> ```bash
> docker compose -f docker-compose.upstream.yml run --rm --no-deps --entrypoint "" hermes-gateway python3 -c "
> import yaml
> with open('/opt/data/config.yaml') as f:
>     cfg = yaml.safe_load(f)
> wx = cfg.setdefault('platforms', {}).setdefault('weixin', {})
> wx.setdefault('extra', {})['base_url'] = 'https://ilinkai.weixin.qq.com'
> with open('/opt/data/config.yaml', 'w') as f:
>     yaml.dump(cfg, f, default_flow_style=False, allow_unicode=True)
> print('weixin base_url pinned')
> "
> docker restart hermes-gateway
> ```

### `data/config.yaml` — runtime settings

Auto-created from `docker/hermes-config.yaml` on first start.  
Edit directly; no rebuild needed — takes effect on next container restart.

### Change the model

Edit `data/config.yaml`:

```yaml
model:
  default: 'llama3.3:70b' # any model pulled in Ollama
  context_length: 131072
```

Then restart the containers:

```bash
docker compose restart hermes-web hermes-gateway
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

The default reference is `ghcr.io/jzkk720/hermes-agent:sha-251d267@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a`. The fork publishes its own image (with Weixin QR onboarding + dashboard auth) to GHCR via the `fork-ghcr-publish.yml` workflow. If Docker reports a timeout or `failed to do request: Head ...`, treat it as a GHCR connectivity or auth problem on the machine.

```bash
docker login ghcr.io
docker pull ghcr.io/jzkk720/hermes-agent:sha-251d267@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a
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
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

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
