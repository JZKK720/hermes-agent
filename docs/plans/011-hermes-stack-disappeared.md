# Why the hermes-agent stack disappeared (2026-11-30, ~18:25)

Short answer: **the containers were removed, the data was not.** Nothing was lost, and the
stack is back on the same pinned image. The cause is a recurring collision with a *second*
Hermes deployment, not a defect in this repo.

---

## What was found

| Fact | Value |
|---|---|
| Containers after the event | `hermes-gateway`, `hermes-web`, `hermes-postgres` **did not exist** (not even in `Exited`) |
| Volumes | `hermes-agent_postgres_data`, `hermes-agent_hermes_web_gateway_default_log` — **intact** |
| Network | `hermes-agent_default` — **intact** |
| Host data | `data/state.db` 21,602,304 B, 16 sessions, 36 skills — **intact** |
| Images | all four pinned digests (`a816ec5f`, `2f14c2ca`, `01d60305`, `652821ec`) — **intact** |
| Other projects | **every** container in every other project survived (35 still running) |

So: a project-scoped container removal. A global `docker system prune -af` is ruled out —
that removes unused images, and all four of our digests were still present. `docker compose
down` is also ruled out as the *sole* action — it deletes the project network, and
`hermes-agent_default` survived.

## Why it keeps happening

`cubecloud-agent-full-hermes-gateway-1` is a **different compose project**
(`D:\users\joeyzh\github-pr\cubecloud-agent`, file declares `name: cubecloud-agent-full`)
that runs **the same fork image** on the **same host port**:

```
cubecloud-agent-full-hermes-gateway-1   0.0.0.0:8642->8642/tcp   ghcr.io/jzkk720/hermes-agent
hermes-gateway (this repo)              0.0.0.0:8642->8642/tcp   ghcr.io/jzkk720/hermes-agent@sha256:a816ec5f…
```

The two cannot coexist. Every restart becomes a race:

1. Whoever binds `8642` first wins.
2. The loser fails with `Bind for 0.0.0.0:8642 failed: port is already allocated`.
3. Its `restart: unless-stopped` policy keeps retrying, so it reclaims the port the moment
   the other side stops.

This session it surfaced twice, and it is the reason the earlier MOA diagnosis took longer
than it should have: at one point `:8642` was answering from the *other* deployment.

### A trap worth remembering

When the gateway is created **while `8642` is still held**, Docker records the container with
`HostConfig.PortBindings` set but `NetworkSettings.Ports` empty — and it does **not** retry:

```
$ docker inspect hermes-gateway --format '{{json .NetworkSettings.Ports}}'
{"8642/tcp":[],"8644/tcp":[]}      # container "Up (healthy)", port unreachable from host
```

Stopping whatever holds the port is **not** enough. The container must be **recreated** after
the port is free, or it stays up and healthy with no host binding:

```bash
docker compose -f docker-compose.upstream.yml up -d --force-recreate hermes-gateway
```

## Permanent fix (pick one — the current state is only a truce)

1. **Give them different host ports (recommended).** In
   `cubecloud-agent\deploy\docker\docker-compose.quickstart.yaml`, map its gateway to
   `8643:8642` (or drop the `ports:` entry entirely — it is not the deployment you drive).
   Then both stacks run permanently with no race.
2. **Remove the duplicate.** `cubecloud-agent-full` runs the same Hermes image with its own
   `/opt/data` volume and 0 sessions. If that project exists for the ASR/TTS/workspace
   sidecars, delete the `hermes-gateway` service from its compose file so this repo owns
   Hermes on this machine.
3. **Truce (current).** `docker update --restart=no` + `docker stop` on the duplicate, then
   recreate ours. Works until that project is next brought up.

## Restore the duplicate (reverses what this session did)

```bash
docker update --restart=unless-stopped cubecloud-agent-full-hermes-gateway-1
docker start cubecloud-agent-full-hermes-gateway-1     # will re-conflict on 8642
```

It will take `8642` back and this repo's gateway will fail on its next restart. That is the
whole problem, and why option 1 or 2 is worth doing.

## Restore this stack (what was done)

```bash
cd D:/users/joeyzh/github-pr/hermes-agent
docker stop cubecloud-agent-full-hermes-gateway-1      # free 8642
docker compose -f docker-compose.upstream.yml up -d
docker compose -f docker-compose.upstream.yml up -d --force-recreate hermes-gateway   # re-bind the port
```

Verified after restore:

| Probe | Result |
|---|---|
| `docker compose ps` | 3/3 healthy |
| image | `sha256:a816ec5f…` (the pinned one) |
| version | `v0.23.5+106.g8421742` |
| `9119/api/status` | 200, config 54/54, gateway running |
| `8642/health` | 200 |
| `/v1/chat/completions` | `RESTORED-OK` |
| `/v1/audio/speech` | 200 |
| state | 21,602,304 B, 16 sessions, 36 skills |

No code changed for this. `docs/plans/010-moa-provider-switch.md` covers the separate MOA bug.
