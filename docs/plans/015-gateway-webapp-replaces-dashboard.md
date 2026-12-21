# Plan 015 — Serve the Webapp from the gateway listener, replacing the `hermes-web` dashboard

Status: **implemented and verified live on 2026-12-21.**
Scope: this repo's three-container stack (`docker-compose.upstream.yml`), the dashboard
WebSocket relay in `hermes_cli/web_server_session_relay.py`, and the `webapp.*` block in
`data/config.yaml`.

---

## 1. Symptom

The dashboard's chat pane showed, permanently:

```
gateway sidecar disconnected — gave up after 5 attempts, use Reconnect
```

`SIDE_CAR_GAVE_UP_MESSAGE` is defined in `web/src/components/ChatSidebar.tsx:88-90` and is
surfaced only after `SIDE_CAR_MAX_RECONNECT_ATTEMPTS` (5) bounded-backoff redials of the
`/api/ws` socket all fail.

## 2. Root cause

The dashboard was dialing an **ephemeral loopback port inside a different container**.

Evidence, gathered layer by layer:

| Layer | Observed |
|---|---|
| Browser → dashboard `/api/ws` | Upgrade succeeds, then the server closes it: `4513 gateway_unavailable: dial_failed` |
| Dashboard relay → gateway discovery | As uid 10000: `state=ready`, `endpoint.api_origin='http://127.0.0.1:42147'` |
| Dashboard relay → dial | `gateway_client.py:49` builds `ws://127.0.0.1:42147/api/ws` from that origin, verbatim |
| Reachability | `hermes-web → 127.0.0.1:42147` = **refused**; `hermes-gateway → 127.0.0.1:42147` = **200** |

The address is the gateway's *private* listener, whose port is OS-assigned because
`gateway.api_port` defaults to `0` ("ephemeral", `hermes_cli/config_defaults.py:2047`).
The two containers share the bridge network `hermes-agent_default`, where `127.0.0.1`
means *this container*, so nothing answers on 42147 from the dashboard's side.
`hermes_cli/web_server_session_relay.py:320` turns that `OSError` into
`GatewayUnavailable("dial_failed", …)`, which the browser renders as 4513.

Upstream documents the prerequisite: running the dashboard as a separate container "is
supported when it shares the host PID and network namespace (`network_mode: host`)"
(`apps/docs/content/en/user-guide/docker.md:252`). Neither compose lane here used host
networking, so this configuration could never have worked — it was not a regression
introduced by the v1.0.8 sync.

### Two dead ends worth recording

Both cost time and both looked convincing:

- **`docker exec` runs as root; the dashboard runs as uid 10000.** Probing discovery via
  plain `docker exec` reported `unsafe_control_path: /opt/data is owned by uid 10000,
  expected uid 0 (gateway user)` — a *different* failure that masked the real one.
  Re-running with `docker exec -u 10000` produced `state=ready` and the ephemeral origin.
  Any probe of this stack's gateway discovery must pass `-u 10000`.
- **The gateway takes ~150 s to open its listeners.** An early test concluded that
  enabling `webapp.enabled` *displaced* the 8642 API server, because 8642 was still closed
  after ~2 min. Waiting the full startup showed **both** 8642 and 9119 listening. The
  healthcheck's own budget is `start_period: 60s` plus `retries: 3 × interval: 30s`, which
  is why a naive 2-minute wait reads as "down".

## 3. Fix

The gateway's own listener already serves the Webapp **in process** — `gateway/run_api.py`
dispatches `scope['path'] == '/api/ws'` to `tui_gateway.ws` directly (line 574), with no
relay hop. Serving the Webapp from that listener therefore deletes the failing dial
entirely rather than trying to route around it.

Changes:

1. `data/config.yaml`: `webapp.enabled: true`, `webapp.host: 0.0.0.0`,
   `webapp.port: 9119`, `webapp.public_url: ""`. Port 9119 reuses the address operators
   already know; `0.0.0.0` is required for Docker port forwarding and the auth gate
   engages automatically on a non-loopback bind.
2. `docker-compose.upstream.yml`: publish `127.0.0.1:9119:9119` on `hermes-gateway`, with
   a comment recording why (the relay hop and its failure mode).
3. Removed the separate `hermes-web` dashboard container.

`API_SERVER_ENABLED=true` keeps the 8642 API server up on the same container, so
cubecloud's `HERMES_BASE_URL` and its `/v1/stack/status` probe continue to work unchanged.

**Ports need a recreate, not a restart.** `docker compose restart` keeps the old port
mapping; `up -d --force-recreate --no-deps hermes-gateway` is required for a new
`ports:` entry to take effect.

## 4. Verification

| Check | Result |
|---|---|
| `http://127.0.0.1:8642/health` | `200 {"status":"ok","platform":"hermes-agent","version":"1.0.8"}` |
| `http://127.0.0.1:9119/api/health` | `200 {"ok":true,"version":"1.0.8",...}` |
| `POST /auth/password-login` on 9119 | `200` (same `HERMES_DASHBOARD_BASIC_AUTH_*` credentials) |
| `POST /api/auth/ws-ticket` on 9119 | `200`, 43-char ticket |
| **`ws://127.0.0.1:9119/api/ws?ticket=…`** | **OPEN** — no `dial_failed` |
| `GET /` on 9119 | `302` to login (gate engaged, as designed) |
| Served bundle | `apps/desktop/dist-webapp/assets/index-DYL43Svk.js` (the Webapp, not the dashboard) |
| Stack | `hermes-gateway` healthy, `postgres` healthy, `hermes-web` gone |

## 5. Consequences

- **One core, one writer.** `data/state.db` previously had two processes (dashboard and
  gateway) on the same SQLite file across a virtiofs bind mount; the gateway logged
  `existing WAL-mode database is on a cross-VM filesystem …`. The gateway is now the sole
  writer.
- **The deprecation banner is gone** with the dashboard bundle. It was client-side only
  (`sessionStorage`), so nothing server-side needs clearing. Verified: the string
  `deprecated` does not appear in the served Webapp bundle.
- **Weixin browser QR onboarding no longer has a UI, but the API survived.** This is
  narrower than "the feature is gone" and worth stating precisely, because it decides
  whether anything was lost:
  - The four endpoints are still registered in the app the Webapp serves:
    `/api/messaging/weixin/onboarding/start`, `/{session_id}`,
    `/{session_id}/status`, `/{session_id}/apply`. The Weixin QR session manager
    (`gateway/platforms/weixin_qr_session.py`) is intact.
  - The **Webapp bundle never calls them.** Grepping the served Webapp assets for
    `messaging/*/onboarding` returns only `messaging/telegram/onboarding/…`; the desktop
    app's `api/messaging.ts` has Telegram onboarding and no Weixin equivalent.
  - So the dashboard's `WeixinOnboardingPanel` was the only caller, and it is gone.
    Nothing was deleted server-side — a future UI could use those routes unchanged.
  - Replacement for an operator today: the CLI wizard,
    `docker compose run --rm hermes-gateway hermes gateway setup`, which renders an ASCII
    QR plus a scannable URL from the installed `weixin` catalog plugin.
- **Rollback** is `git checkout docker-compose.upstream.yml`, set `webapp.enabled: false`,
  and `docker compose up -d`. Note the caveat recorded in plan 014: the two processes
  previously shared `state.db`, so transcript state written by whichever process served
  last is what the other will see on the way back.
- **An orphaned volume remains.** `hermes-agent_hermes_web_gateway_default_log` (4.3 MB of
  the dashboard's own gateway log files, last written 2026-11-04) is no longer referenced
  by any service. It is inert; delete it with
  `docker volume rm hermes-agent_hermes_web_gateway_default_log` once you are confident no
  old dashboard log is wanted.

## 6. Follow-ups not in scope

- `docker-compose.yml` (the other fork lane) still declares a `hermes-web` dashboard
  (`docker-compose.yml:97`, `command: ["dashboard", …]` at line 108) and
  `docker-compose.windows.yml` declares a `dashboard` service (line 63, command at line
  89). Both use the same split-dashboard design and have the identical latent relay bug:
  switching to either lane reproduces "gateway sidecar disconnected". They were left
  alone because only the upstream lane runs here, and their tests
  (`tests/deploy/test_compose_image_pin.py`, `test_compose_security.py`) still encode the
  old topology for those files. A fix needs the same three parts per lane: `webapp.*` in
  the mounted config, a published `9119` on that lane's gateway service, and removal of
  the dashboard service.
- The `weixin-reconnect` skill still documents "Option A — Web Dashboard (recommended)";
  that UI no longer exists. It should promote the CLI wizard. The API routes remain, so
  the skill's step-3/4/5 triage is unaffected.
- `hermes-agent_hermes_web_gateway_default_log` is orphaned (see §5) and can be pruned.
