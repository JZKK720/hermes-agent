---
description: "Use when syncing this fork with upstream main, comparing fork divergence, keeping the deployment wrapper aligned with its published digest-pinned GHCR image, preserving data/.env credentials and Postgres state, or smoke-testing container updates."
name: "Fork Maintenance"
applyTo:
  - "docker-compose.yml"
  - "docker-compose.upstream.yml"
  - "docker-compose.windows.yml"
  - "INSTALL.md"
  - "docker/*.sh"
  - "docker/*.yaml"
  - ".github/workflows/fork-ghcr-publish.yml"
---

# Fork Maintenance

## Start From Current State

- Verify remotes before planning merges. The usual layout in this fork is `origin` for the personal fork and `upstream` for `NousResearch/hermes-agent`, but always confirm with `git remote -v`.
- Read [docker-compose.yml](../../docker-compose.yml), [docker-compose.upstream.yml](../../docker-compose.upstream.yml), [docker-compose.windows.yml](../../docker-compose.windows.yml), [INSTALL.md](../../INSTALL.md), [docker/hermes-config.yaml](../../docker/hermes-config.yaml), and the [fork image workflow](../workflows/fork-ghcr-publish.yml) before proposing Docker changes. Read [docker/entrypoint.sh](../../docker/entrypoint.sh) when startup behavior or image-entrypoint drift is part of the task. (`docker-publish.yml` is upstream-only: it is gated on `github.repository == 'NousResearch/hermes-agent'` and never runs on this fork.)
- The upstream container reference is [website/docs/user-guide/docker.md](../../website/docs/user-guide/docker.md).

## Safety Rules

- Preserve local runtime state: never overwrite, regenerate, or delete `data/.env`, `data/config.yaml`, `data/SOUL.md`, `data/memories/`, `data/sessions/`, or the `postgres_data` volume unless the user explicitly asks.
- On native Windows, `%USERPROFILE%\.hermes` is the only authoritative runtime
  data path for `docker-compose.windows.yml`. Do not replace an established
  directory with repository `data/`; import only a legacy `data\.env` when the
  canonical home `.env` does not yet exist.
- Avoid destructive reset commands like `docker compose down -v` or deleting `data/` during sync or image-migration work.
- Do not push fork-specific deployment changes to `upstream`. Merge or rebase locally, then push only to `origin` unless the user explicitly wants an upstream contribution.
- Treat bind-mounted files as part of the deployment contract. By default [docker/hermes-config.yaml](../../docker/hermes-config.yaml) stays mounted, so upstream image updates can still be partially shaped by local config. If a task reintroduces [docker/entrypoint.sh](../../docker/entrypoint.sh) or another overlay, call out that additional pinning risk explicitly.

## Evaluating Upstream Images

- All three Compose lanes default to the same immutable fork image, `ghcr.io/jzkk720/hermes-agent:v1.1.3-214.g381b1b6@sha256:c5b4963b8b0720f484b1d089d67ab09e6fbeaf0d7b6284eb30133f6747a31aa0`. `HERMES_FORK_IMAGE` remains an explicit override for image testing; leaving it unset must resolve to the pinned tag and digest rather than `latest`.
- The fork publishes its own GHCR image via [fork-ghcr-publish workflow](../workflows/fork-ghcr-publish.yml), which builds from the fork's source (upstream + OpenAI `/v1/audio/*` voice routes + fork deployment/provider patches) on every push to main. Publishing a newer image does not advance the deployment pin automatically.
- When advancing the fork image, update `docker-compose.yml`, `docker-compose.upstream.yml`, `docker-compose.windows.yml`, `tests/deploy/test_compose_image_pin.py`, and the active operator docs/instructions that state the pin (`README.md`, `INSTALL.md`, `quick-deploy.instructions.md`, `fork-sync-update.instructions.md`, and `docker-deployment-docs.instructions.md`) together. Keep both the source tag and digest, then run the canonical image-pin test plus `docker compose config --quiet` and `docker compose config --images` for every lane.
- Preserve loopback-only host publication of the authenticated gateway:
  [docker-compose.yml](../../docker-compose.yml) and
  [docker-compose.upstream.yml](../../docker-compose.upstream.yml) bind
  `127.0.0.1:8642:8642` and `127.0.0.1:8644:8644`; in-stack consumers continue
  to use `hermes-gateway:8642`. The `8644` mapping is present, but the webhook
  platform remains inactive until enabled. All-interface publication is
  explicit opt-in only.
- For routine stack refreshes in this fork, prefer `docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans`; do not switch to `--build` or a mutable image tag unless the user is explicitly testing image contents.
- Treat [docker-compose.upstream.yml](../../docker-compose.upstream.yml) as the preferred pulled-image refresh lane for this fork when keeping fork-local mounts and state with the pinned published image.
- Re-check whether the default [docker/hermes-config.yaml](../../docker/hermes-config.yaml) mount and any optional overlays are still necessary; they preserve the fork wrapper but can also block future upstream behavior changes.

## Merge and Divergence Checks

- Inspect divergence with `git fetch upstream --prune`, `git fetch origin --prune`, and `git rev-list --left-right --count origin/main...upstream/main` before discussing merge strategy.
- If the fork carries local-only deployment commits, keep them on `origin/main` or a dedicated branch. Do not merge `upstream/main` into the fork unless the user explicitly asks for that sync path.
- If the user wants to review upstream without integrating it yet, compare commits and diffs without rewriting remotes or force-pushing.

## Smoke Test Expectations

- After editing compose or deployment docs, validate with `docker compose config`.
- For pinned fork-image stacks, use `docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans`.
- Check `docker compose ps`, the dashboard health endpoint `http://127.0.0.1:9119/api/status`, and the agent API `http://127.0.0.1:8642/v1/models` when available.
- Report any step that would change credentials, rebuild volumes, or replace mounted config before doing it.
## Gateway container exiting 75 / "Another gateway already owns this host"

Symptom: `hermes-gateway` sits at `Exited (137)` or restarts forever, its logs repeat
`❌ Another gateway already owns this host: PID <n> (no bound port; profiles: default)`,
and `8642`/`8644` never bind on the host. `hermes-web` reports healthy the whole time.

Cause: both containers share the bind-mounted `data/` → `/opt/data`, and **exactly one
gateway per host** may own the lock in `/opt/data/.local/state/hermes/gateway-locks/`.
The image's boot reconciler (`/etc/cont-init.d/02-reconcile-profiles` →
`hermes_cli/container_boot.py`) decides each container's role from **its own argv**. If
`hermes-web`'s `command:` wraps the hermes invocation in a shell
(`["sh", "-lc", "… exec hermes dashboard …"]`), the role reads as "not the dashboard",
so `hermes-web` registers and starts `gateway-default`, wins the lock, and the real
gateway container starves.

Diagnose:

```bash
docker exec hermes-web ls /run/hermes-service/     # gateway-default must NOT appear here
docker exec hermes-gateway ls /run/hermes-service/ # gateway-default belongs here only
docker exec hermes-web cat /opt/data/.local/state/hermes/gateway-locks/host-gateway.json
```

Fix: give each service its subcommand directly instead of a shell wrapper — the image's
`docker/main-wrapper.sh` maps a non-executable `$1` to `hermes <args>`:

```yaml
# hermes-web
command: ["dashboard", "--host", "0.0.0.0", "--port", "9119", "--no-open"]
# hermes-gateway
command: ["gateway", "run"]
```

Then `docker compose -f docker-compose.upstream.yml up -d --force-recreate` and confirm
`/run/hermes-service/` no longer lists `gateway-default` inside `hermes-web`.

A host-native `hermes gateway run` / `hermes dashboard` also holds `8642`/`9119` and
makes the compose bind fail with *"Only one usage of each socket address"*; stop it
(`hermes gateway stop`) before bringing the container stack up.

Note: teaching `container_boot` to unwrap a shell `command:` was considered and
deliberately **not** done. The compose files are ours, upstream's own compose uses the
direct form too, and a code-side unwrap would be a second fix for an already-fixed bug —
dead code kept alive only to guard against a YAML edit we control. Keep the subcommand
direct instead.
