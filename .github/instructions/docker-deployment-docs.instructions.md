---
description: "Use when editing docker-compose.yml, INSTALL.md, docker deploy scripts, or deployment comments for the Ollama/OpenSpace stack. Keeps Docker docs aligned with the actual image source, state-preserving update commands, and mounted local customizations."
name: "Docker Deployment Docs"
applyTo:
  - "docker-compose.yml"
  - "docker-compose.upstream.yml"
  - "INSTALL.md"
  - "docker/*.sh"
  - "docker/*.ps1"
  - "docker/*.yaml"
---

# Docker Deployment Docs

- Keep deployment comments and install docs aligned with the real compose behavior. If the stack uses a pulled image, the docs should prefer `docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans`, not `--build`.
- The routine fork deployment default is the immutable `ghcr.io/jzkk720/hermes-agent:v1.1.1-204.ged3a0cf@sha256:8fef6067433d6e11efcaa84f0361b79f51e43f211fa3f498b17d9e14e675d8ad` reference. `HERMES_FORK_IMAGE` may override it for explicit testing, but a mutable `latest` tag is override-only and must never be described as the default.
- Preserve mention of fork-local overlays when they exist. In this repo, [docker/hermes-config.yaml](../../docker/hermes-config.yaml) stays bind-mounted in the default compose lane, while the default stack uses the pinned image's baked-in entrypoint instead of mounting [docker/entrypoint.sh](../../docker/entrypoint.sh).
- Treat [docker-compose.upstream.yml](../../docker-compose.upstream.yml) as the preferred pulled-image refresh lane for this fork's routine updates against the published, pinned fork image.
- If `8644` is documented, state that the mapping is present but the webhook
  platform is inactive until enabled; do not imply that publishing the port
  starts the listener.
- Keep `docker-compose.yml` and `docker-compose.upstream.yml` port mappings in
  sync. The canonical gateway mappings are `127.0.0.1:8642:8642` (API server,
  which also serves `/health`) and `127.0.0.1:8644:8644` (inactive webhook
  until enabled). All-interface publication is explicit opt-in only. If one
  compose file exposes a port differently, treat `docker-compose.upstream.yml`
  as the reference and sync the other. See
  [api-gateway-ports.instructions.md](api-gateway-ports.instructions.md) for
  the full port map and env var reference.
- The INSTALL.md Ports Reference table must list all exposed host ports: `9119` (dashboard), `8642` (API server + `/health`), `8644` (webhook), `5433→5432` (PostgreSQL). Update the table whenever a port binding changes.
- Treat `data/.env`, `data/config.yaml`, and the PostgreSQL volume as persistent state in both docs and commands. Avoid suggesting `docker compose down -v` except for explicit reset instructions.
- Native PowerShell uses `docker-compose.windows.yml` and treats
  `%USERPROFILE%\.hermes` as its only authoritative state directory. Commands and
  docs for that lane must not inject or describe a second repository `data/.env`.
- When changing update instructions, include a smoke-test step that checks `docker compose ps`, the dashboard status endpoint, and the API endpoint used by OpenSpace.