# Hermes Fork Upgrade — 2026-11-30 Sync Plan

Status: **plan authored; local stack already repinned and verified green**
Scope: fork `JZKK720/hermes-agent` ⇄ upstream `NousResearch/hermes-agent`, and the local
three-container Docker Compose stack that runs the fork GHCR image.

> **Read this first.** An earlier reading of this repo said the fork was `97 ahead / 6430
> behind` with **261 merge conflicts**. That was an artifact of the squash-merge in PR #11:
> it threw away the upstream ancestry, so `git merge-base` picked a commit 13 days older than
> the last real sync. Measured against the **true** sync point the fork is
> **97 ahead / 4703 behind with exactly 4 conflicts**. §2 proves this and §3 is the fix.
> Do not plan a merge off the 261 number.

---

## 0. State verified by this session

Everything below was measured on 2026-11-30, not recalled.

| Fact | Value | How |
|---|---|---|
| Local `main` == `origin/main` | yes, both `0652c00398` | `git rev-list --left-right --count main...origin/main` → `0  0` |
| Working tree | clean except 6 untracked scratch files (§8) | `git status --short` |
| Last real upstream sync | `081e8d9b75` (2026-11-13 20:52 -0800) | second parent of the discarded merge `d821d85008` |
| Commits behind upstream (true) | **4,703** | `git rev-list --count 081e8d9b75..upstream/main` |
| Commits behind (as reported by git) | 6,430 | `git rev-list --count origin/main..upstream/main` — inflated by the §2 bug |
| Fork-only commits since true sync | 97 (85 `git cherry` `+`, 0 `-`) | `git rev-list --count 081e8d9b75..origin/main` |
| Merge conflicts (true base) | **4 entries / 3 files** | `git merge-tree --merge-base=081e8d9b75` |
| Merge conflicts (what git reports) | 261 entries / 242 paths | `git merge-tree` with the wrong base |
| Config schema | `_config_version` 53 on disk **and** both images | `DEFAULT_CONFIG` read inside each image |
| Upstream head | `64a0dbbced` (2026-11-29) | `git log -1 upstream/main` |
| Upstream release line | `v0.23.5` published 2026-11-28 (Docker Hub `latest` = same digest) | Docker Hub v2 API |
| Fork GHCR image from `main` | `sha256:01d6030571…`, stamp `0.23.1+6533.g0652c00` | `python scripts/ghcr_tags.py --digest sha-0652c00` + `install-stamp.json` |
| Upstream on GHCR | **does not exist** — `ghcr.io/nousresearch/hermes-agent` → HTTP 401 | `python scripts/ghcr_tags.py --repository nousresearch/hermes-agent` |

### Already done this session — the local stack is current

The pin was stale, not the code. `main` had 4 commits past the deployed image's commit
(`9a570933a4`), CI had already published a build for the new tip, and `.env` still pointed at
the old digest.

| Step | Result |
|---|---|
| `docker pull …@sha256:01d6030571…` | pulled; `revision` label and `install-stamp.json` both name `0652c00398`, `dirty: false`, `source: ci` |
| `.env` `HERMES_FORK_IMAGE` repinned | `sha256:652821ec…` (stamp `0.23.1+6529.g9a57093`) → `sha256:01d6030571…` (stamp `0.23.1+6533.g0652c00`) |
| `docker compose -f docker-compose.upstream.yml up -d --force-recreate --remove-orphans` | 3/3 recreated |
| Rollback backup | `.env.bak-pin-20261130-145128` |

Post-deploy smoke, all green:

| Probe | Result |
|---|---|
| `docker compose ps` | 3/3 `(healthy)` |
| running image id | `sha256:01d6030571…` on both app containers |
| `hermes --version` | `v0.23.1+6533.g0652c00 (2026.9.24) · upstream 0652c003` |
| container `Config.Cmd` | `["gateway","run"]` / `["dashboard","--host","0.0.0.0","--port","9119","--no-open"]` — direct argv, no `sh -lc` |
| gateway health | `status=healthy failing=0` |
| `http://127.0.0.1:9119/api/status` | **200**; `config_version 53/53`; `gateway_running true`; api_server / weixin / webhook all `connected` |
| `http://127.0.0.1:8642/health` | 200 |
| `POST /v1/chat/completions` | real completion, `"SYNC-OK"` |
| `POST /v1/audio/speech` (fork-only route) | **200**, 11,232 bytes, `audio/mpeg` |
| `9119/api/config` with no credentials | **401** — dashboard auth still enforced |
| `docker port hermes-postgres` | `127.0.0.1:5433` |
| `port: 8789` drift grep | `clean` |
| `/opt/data` owner | `10000:10000` |
| runtime state | `state.db` 21,602,304 B; 16 sessions; 36 skills; 4 memories; postgres `select 1` → 1 |

---

## 1. Goal

Bring `main` — and therefore the fork GHCR image and the local stack — onto a recent
upstream release, **without** losing the 11 fork runtime patch files, and **without** the
next sync paying the 261-conflict tax again.

Non-goals: rewriting the fork's history, dropping the weixin web QR onboarding, or moving the
stack off the fork image onto `nousresearch/hermes-agent`.

---

## 2. Root cause: the squash broke ancestry, and it is why the numbers look wrong

PR #11 was **squash-merged**. The branch that was reviewed contained a real merge commit:

```
d821d85008  merge upstream/main (1,727 commits)
  parent 1: c22243775f  ← fork work
  parent 2: 081e8d9b75  ← upstream at sync time (2026-11-13)
```

The squash replaced that with `9a570933a4`, a single-parent commit. Consequences, all
confirmed:

| Consequence | Evidence |
|---|---|
| `git merge-base origin/main upstream/main` returns `abeeef4d49` (2026-11-13, *before* the sync) instead of `081e8d9b75` | `git merge-base --all` |
| `upstream/main` is **not** an ancestor of `main` | `git merge-base --is-ancestor 081e8d9b75 origin/main` → exit 1 |
| The next sync re-walks 1,727 already-merged commits | 4,703 = 1,727 (re-walk) + 2,976 (genuinely new) |
| `git cherry` inflates fork-only patches to 85+ by re-listing rewalked patches | 85 `+` / 0 `-` |
| The overlap table reports 1,763 files "changed on both sides" instead of 12 | `python scripts/fork_sync_facts.py` |
| **261 merge conflicts** are reported instead of 4 | `git merge-tree` with each base |
| `scripts/releases/distance.py` counts from `v2026.9.21`, not `v2026.9.24`, so the stamp reads `0.23.1` not `0.23.2` | tags reachable from each commit |

Fix, proven to work without touching `main` (a throwaway commit was built with
`git commit-tree` and then discarded):

```
tree of origin/main, parents = [origin/main, 081e8d9b75]
→ merge-base with upstream/main = 081e8d9b75
→ merge-tree conflicts = 4
```

That is the whole fix: **one ancestry link**. It costs nothing at runtime, changes no file,
and turns a 261-conflict merge into a 3-file merge. The release-tag ancestry also comes back,
so the next CI stamp reads `0.23.x` from the real base instead of `0.23.1`.

---

## 3. Task list

### Task 1 — Land the ancestry reconnect on `main`

- [ ] **Step 1: Confirm the current state is unchanged**

```bash
cd /d/users/joeyzh/github-pr/hermes-agent
git fetch origin --prune && git fetch upstream --prune
git rev-parse --short main origin/main        # both 0652c00398
git worktree list                              # only the main checkout
```

- [ ] **Step 2: Build the reconnect commit on a branch, not on `main`**

```bash
git checkout -b fix/restore-upstream-ancestry origin/main
git commit-tree "$(git rev-parse HEAD^{tree})" \
  -p HEAD -p 081e8d9b75 \
  -m "chore: restore upstream ancestry dropped by the PR #11 squash

PR #11 squash-merged a branch whose content included a real merge commit
(d821d85008) with upstream's 081e8d9b75 as its second parent. The squash kept
the tree and threw the edge away, so git merge-base fell back to abeeef4d49 —
a commit from before the sync — and every sync since has re-walked 1,727
already-merged upstream commits.

That is not cosmetic. Measured against abeeef4d49 this fork reports 6,430
commits behind and 261 merge conflicts across 242 paths; against the true sync
point it is 4,703 behind and 4 conflicts in 3 files. The inflated numbers make
a routine sync look like a rewrite and hide the real, small conflict surface.

The tree is byte-identical to origin/main; only the parent edge changes. The
release tags v2026.9.11..v2026.9.24 come back into ancestry too, so
scripts/releases/distance.py stops stamping images from v2026.9.21.

Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"
```

- [ ] **Step 3: Prove the tree is unchanged and the ancestry is fixed**

```bash
test "$(git rev-parse HEAD^{tree})" = "$(git rev-parse origin/main^{tree})" && echo "tree identical"
git merge-base --all HEAD upstream/main                       # 081e8d9b75b2bedae297a89232b04ef9be7b26a0
git merge-tree --write-tree --name-only HEAD upstream/main 2>&1 | grep -c CONFLICT   # 4
```

- [ ] **Step 4: Open the PR and merge it with a merge commit, never a squash**

The reconnect only survives a **merge** commit (or a rebase, which would preserve the second
parent's reachability through the tag graph but not the parent edge). Squash-merging this PR
re-introduces the exact bug it fixes.

```bash
git push -u origin fix/restore-upstream-ancestry
gh pr create --repo JZKK720/hermes-agent --base main \
  --title "chore: restore upstream ancestry dropped by the PR #11 squash" --body-file /tmp/body.md
gh pr merge --merge --delete-branch      # NOT --squash, NOT --rebase
```

- [ ] **Step 5: Re-measure from the merged `main`**

```bash
git checkout main && git pull --ff-only
python scripts/fork_sync_facts.py    # after fixing Task 2's default
```

Expected: `merge-base = 081e8d9b75`, `commits behind upstream = 4703`,
`fork-only patches = 97 '+'  0 '-'`, `merge conflict-free = NO` with **4** conflict lines.

---

### Task 2 — Fix the tool that produced the wrong numbers

`scripts/fork_sync_facts.py` defaults `--base` to the tag `fork-tip-pre-sync-20261116`, which
resolves to `ce476f23b1` — a commit from *before* the last sync. That is why a run today
prints `merge-base = f97608f178`, `+85` cherry patches, and 17 overlapping files: it diffs a
13-day-old tree against today's.

- [ ] **Step 1: Default `--base` to `origin/main`, not a stale tag**

The docstring already argues for this ("Base is the fork tip, not origin/main: once upstream
is merged, origin/main is the *old* fork state"). After Task 1 the fork tip *is* `origin/main`
and has a correct merge-base, so the caveat no longer applies.

```python
parser.add_argument("--base", default="origin/main", help="fork tip (default: origin/main)")
```

- [ ] **Step 2: Report the true merge-base when the ancestry edge is missing**

Add, next to the `merged` probe, a check that the documented sync point is reachable:

```python
print(f"ancestry edge intact      : {'YES' if merged else 'NO (squash dropped it — see docs/plans/009)'}")
```

- [ ] **Step 3: Add a regression test**

`tests/scripts/test_fork_sync_facts.py`: build a throwaway repo where a squash drops a merge's
second parent, assert `merge-base` moves back and the reported conflict count explodes, then
assert the reconnect commit restores both. This is the behaviour the script exists to report,
so it is a contract, not a change-detector.

---

### Task 3 — Resolve the 4 real conflicts

Three files, all small. **Keep both sides** in every case; none of these is a "pick one".

- [ ] **Step 1: `plugins/platforms/weixin/adapter.py` — modify/delete**

Upstream `880c95e7fa refactor(weixin): Weixin leaves core for the official weixin plugin`
deletes the bundled copy. The fork **still relies on the bundled copy**: the running gateway
loads `hermes_plugins.platforms__weixin.adapter` from
`/opt/hermes/plugins/platforms/weixin`, and `hermes plugins list` reports
`weixin-platform … bundled`. The fork also carries 45 lines upstream does not have — the
`normalise_ilink_base_url()` fix for iLink handing back `ilinkai.wechat.com`.

Resolution: **keep the file**. Run `git add plugins/platforms/weixin/adapter.py` and leave the
content as the fork has it. Do **not** delete it to "follow upstream": the fork's QR onboarding
(`hermes_cli/web_server_messaging.py`, `gateway/platforms/weixin_qr_session.py`) imports from
`gateway.platforms.weixin_qr_session` and expects the bundled plugin to register the platform.

- [ ] **Step 2: `hermes_cli/web_routers/messaging.py` — 2 content hunks**

Both are additive imports/models. Keep both sides.

Hunk 1 must end up with `redact_key` **and** the catalog imports:

```python
from hermes_cli.catalog_platform_listing import (
    available_catalog_platforms,
    install_catalog_platform,
    platform_list_signature,
)
from hermes_cli.config import OPTIONAL_ENV_VARS, get_env_path, redact_key
from hermes_cli.process_identity import release_process_group_once_empty, spawn_owned
from hermes_constants import get_hermes_home, get_process_hermes_home
```

Verified present upstream: `redact_key` at `hermes_cli/config.py:2711`,
`get_process_hermes_home` at `hermes_constants.py:257`. Keep the fork's explanatory comment
about the two homes.

Hunk 2 keeps both model sets:

```python
from hermes_cli.web_models import (
    MessagingCatalogInstall, MessagingPlatformUpdate, TelegramOnboardingApply, TelegramOnboardingStart,
    WhatsAppOnboardingApply, WhatsAppOnboardingStart, WeixinOnboardingApply, WeixinOnboardingStart,
)
```

`WeixinOnboardingStart` / `WeixinOnboardingApply` are fork-only additions in
`hermes_cli/web_models.py` (+7 lines) and are not in upstream's `web_models.py`, so they must
travel with the fork side.

- [ ] **Step 3: `tests/gateway/test_api_server.py` — 1 content hunk, both sides large**

HEAD side: 138 lines, the fork's `/v1/audio/transcriptions` test class. Upstream side: 2 lines,
a section header for `/v1/toolsets`. **Keep both**: the audio routes are fork-only
(upstream `api_server.py` has no `v1/audio` at all), so its tests must stay, and upstream's
`TestToolsetsEndpoint` class follows immediately after the marker.

- [ ] **Step 4: `website/docs/user-guide/messaging/weixin.md` — 1 content hunk**

Upstream rewrote the page around the plugin ("no longer part of Hermes core", installed by
default). The fork's side documents the dashboard QR flow (Option A) which the fork ships.
Resolution: take upstream's new framing and **keep the dashboard Option A** section, because
the fork's `/api/messaging/weixin/onboarding/*` routes and `ChannelsPage.tsx` Set-up-with-QR
button exist and work (verified 200/401 behaviour on 9119 this session).

- [ ] **Step 5: Prove nothing was lost**

```bash
git grep -c "normalise_ilink_base_url" -- plugins/platforms/weixin/adapter.py   # ≥ 3
git grep -c "_handle_audio" -- gateway/platforms/api_server.py                  # 4
git grep -c "WeixinOnboardingStart" -- hermes_cli/web_models.py                 # ≥ 1
git grep -c "MessagingCatalogInstall" -- hermes_cli/web_routers/messaging.py    # ≥ 1
git diff --check                                                               # silent
git grep -n '^<<<<<<< \|^>>>>>>> ' -- '*.py' '*.ts' '*.tsx' '*.md'              # silent
```

---

### Task 4 — Decide the target, then merge

- [ ] **Step 1: Pick the target deliberately**

| Option | Behind | Trade-off |
|---|---|---|
| `upstream/main` @ `64a0dbbced` | 4,703 | newest; upstream is mid-cycle on `v0.23.6` RCs (`rc.1-v0.23.6`, `rc.2-v0.23.6`, both tagged, plus an `abandoned-rc.2`) |
| tag `v0.23.5` | fewer | released, image published to Docker Hub — but **not** to GHCR, so the fork still has to build its own image |

Recommendation: **`v0.23.5`** — the fork builds from source anyway, so there is no image
advantage to `main`, and a released tag means the fork's catalog `requires_hermes` gates line
up with a shipped version. `upstream/main` is acceptable if a specific fix is needed; it just
buys RC churn.

```bash
git checkout -b sync/upstream-20261130 main
git merge --no-ff v0.23.5 -m "merge: sync fork with upstream v0.23.5 (2026-11-28)

Merge, never squash — see docs/plans/009 §2 for why the last squash cost 261
phantom conflicts.

Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"
```

- [ ] **Step 2: Resolve per Task 3, then measure the delta**

```bash
python scripts/fork_sync_facts.py --base origin/main
docker compose -f docker-compose.yml config --quiet && echo compose-ok
docker compose -f docker-compose.upstream.yml config --quiet && echo compose-ok
docker compose -f docker-compose.windows.yml config --quiet && echo compose-ok
```

- [ ] **Step 3: Expect a config-schema migration, and check it before deploying**

`_config_version` is **53** today on disk and in both images. A jump to `v0.23.5` will very
likely raise upstream's `DEFAULT_CONFIG["_config_version"]`. Check *before* redeploying:

```bash
docker run --rm --entrypoint python3 <new-image> \
  -c "from hermes_cli.config import DEFAULT_CONFIG; print(DEFAULT_CONFIG['_config_version'])"
```

If it is above 53, the first gateway start auto-migrates `data/config.yaml`. **Back it up
first** — `data/config.yaml.bak-20261130` — and diff after the start. Migration is the one
operation that mutates the file the whole runtime depends on.

- [ ] **Step 4: Catalog gates move with the version**

Upstream `plugin-catalog/` now has 16 entries requiring `>=0.23.2`, 19 requiring `>=0.23.3`,
and 11 requiring `>=0.23.4`; today's image stamps `0.23.1`, so those plugins are invisible.
Task 1 restores the real base version, which is the cheapest way to unlock them. Verify after:

```bash
docker exec hermes-gateway hermes plugins list | head -20
docker exec hermes-gateway hermes --version
```

---

### Task 5 — Release and redeploy, staying pinned to the **fork** GHCR image

Upstream publishes to Docker Hub only; `ghcr.io/nousresearch/hermes-agent` returns 401, i.e.
it does not exist. The fork is the only producer of a GHCR image, so "pin to fork GHCR" is not
a preference — it is the only lane that exists.

- [ ] **Step 1: Never build locally**

`Dockerfile` starts `FROM debian:trixie-20261020@sha256:4c25275…`. `registry-1.docker.io`
answers 401 to an unauthenticated probe from this host and `--pull always` has failed here
before (plan 008 §Task 10). CI is the producer.

- [ ] **Step 2: Merge to `main` with a merge commit, then build from `main`**

```bash
gh pr merge --merge --delete-branch
gh workflow run "Fork Docker Build and Publish to GHCR" --repo JZKK720/hermes-agent --ref main
gh run watch "$(gh run list --workflow 'Fork Docker Build and Publish to GHCR' --limit 1 \
  --json databaseId --jq '.[0].databaseId')" --exit-status
```

- [ ] **Step 3: Resolve the digest with the fork's own helper**

```bash
python scripts/ghcr_tags.py                      # newest last
python scripts/ghcr_tags.py --digest sha-<short> # → the immutable digest to pin
```

- [ ] **Step 4: Verify provenance before pinning**

```bash
IMG=ghcr.io/jzkk720/hermes-agent@sha256:<digest>
docker pull "$IMG"
docker image inspect "$IMG" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
docker run --rm --entrypoint cat "$IMG" /opt/hermes/install-stamp.json
```

The `revision` label and the stamp's `commit` must both equal the merged `main` SHA, with
`dirty: false` and `source: ci`. A mismatch means the tag moved under you.

- [ ] **Step 5: Repin and redeploy**

```bash
cp .env ".env.bak-pin-$(date +%Y%m%d-%H%M%S)"
# edit HERMES_FORK_IMAGE=<new digest> in .env   (secrets file; never commit)
docker compose -f docker-compose.upstream.yml config | grep image:     # confirm the pin resolves
docker compose -f docker-compose.upstream.yml up -d --force-recreate --remove-orphans
```

`pull_policy: missing` on both app services and `pull_policy: missing` + a digest pin on
postgres mean this never touches Docker Hub.

---

### Task 6 — Smoke test (the same matrix this session ran)

Every row must pass before calling the upgrade done.

| # | Probe | Expected |
|---|---|---|
| 1 | `docker compose -f docker-compose.upstream.yml ps` | 3/3 `(healthy)` |
| 2 | `docker inspect hermes-web --format '{{.Image}}'` (and gateway) | the pinned digest |
| 3 | `docker inspect hermes-gateway --format '{{json .Config.Cmd}}'` | `["gateway","run"]`, not a `sh -lc` wrapper |
| 4 | `docker exec hermes-gateway hermes --version` | new stamp, `upstream <sha>` matches `main` |
| 5 | `curl -s -o /dev/null -w '%{http_code}' --noproxy '*' http://127.0.0.1:9119/api/status` | `200` |
| 6 | the same body's `config_version` / `latest_config_version` | equal (migration settled) |
| 7 | `curl … http://127.0.0.1:8642/health` | `200` |
| 8 | `POST /v1/chat/completions` with `API_SERVER_KEY` | a real completion |
| 9 | `POST /v1/audio/speech` | `200` + `audio/mpeg` (fork-only route still wired) |
| 10 | `9119/api/config` with no credentials | `401` (auth gate alive) |
| 11 | `docker port hermes-postgres` | `127.0.0.1:5433` |
| 12 | `grep -q 'port: 8789' /opt/data/config.yaml` | `clean` |
| 13 | `stat -c '%u:%g' /opt/data` | `10000:10000` |
| 14 | `data/state.db` size, session/skill/memory counts | ≥ today's 21.6 MB / 16 / 36 / 4 |
| 15 | `hermes plugins list` | `weixin-platform … bundled`, plus newly-eligible catalog plugins |
| 16 | `docker logs hermes-gateway --since 15m` | no new `Traceback`; `codegraph` MCP parked is expected (§4) |

---

### Task 7 — Record the pin

- [ ] **Step 1:** Update this plan's §0 table with the new digest, stamp, run id and commit.
- [ ] **Step 2:** Mark `docs/plans/008-upstream-sync-implementation.md` as superseded (do not
      rewrite it — its squash finding is still the correct explanation for §2).
- [ ] **Step 3:** Commit `scripts/ghcr_tags.py`, the `fork_sync_facts.py` change, and the plan.

> **Done in this session.** `.gitignore` gained `.env.bak*` and `.env.*.bak*`: the rollback
> copies this plan tells you to make (Step 5 of Task 5) are full credential files, and the
> existing rules (`.env`, `.env.local`, …) matched none of them — `git status` listed
> `.env.bak-pin-20261130-145128` as untracked, one `git add -A` from being committed.
> `git check-ignore` now confirms the rule covers every backup; `data/` was already ignored.

---

## 4. Known issues that are NOT this upgrade's job

These were observed live. None is caused by the repin; all predate it.

| Issue | Detail | Where it belongs |
|---|---|---|
| **SQLite WAL on a bind mount** | Every start logs `existing WAL-mode database is on a cross-VM filesystem (virtiofs/9p)`. Files: `state.db`, `response_store.db`, `cron/executions.db`, `kanban.db`. The same warnings are in `data/logs/agent.log` from before the repin. | Real corruption risk on Docker Desktop for Windows. Fix is either `database.journal_mode: delete` in `config.yaml`, or move `/opt/data` to a named volume. Both change the data layout, so treat as its own task with its own backup. |
| **weixin `errcode=-14`** | `Session expired; pausing for 10 minutes` every 10 min, continuously. Adapter loads fine; the saved iLink token is expired. | Needs a QR re-scan by the phone that holds the account — see `.github/skills/weixin-reconnect/SKILL.md`. Not scriptable; the QR manager needs the gateway's own event loop. |
| **`codegraph` MCP parked** | `MCP server 'codegraph' failed initial connection … FileNotFoundError: 'codegraph'` | The binary is not installed in the image. Either install it in the image or drop it from `data/config.yaml`. |
| **`baseVersion` reads 0.23.1** | `distance.py` counts from the highest reachable release tag; the squash left only `v2026.9.21`. | Task 1 restores `v2026.9.24`; confirm the next stamp reads `0.23.x`. |

---

## 5. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Squash-merging Task 1 silently undoes Task 1 | Merge with `--merge` only. The reconnect has no file content, so a squash produces an empty commit — a clear tell. |
| Upstream later deletes more of what the fork bundles (as it did with weixin) | The weixin case is the template: the fork keeps a working copy, upstream moves it to the catalog. Check `git merge-tree` per sync; 4 conflicts is small enough that they will not be missed. |
| `v0.23.5` raises `_config_version` | Read `DEFAULT_CONFIG` out of the new image **before** deploying (Task 4 Step 3); back up `data/config.yaml`. |
| Upstream ships a *different* `weixin` plugin from the catalog and both register | The fork's bundled plugin wins today; upstream's `weixin_in_use()` returns False when a plugin is listed, so no migration prompt fires. If the catalog copy gets installed later, one of the two must go — verify `hermes plugins list` shows exactly one `weixin` row after every sync. |
| Docker Hub unreachable | Nothing in the lanes pulls from Docker Hub (digest pins + `pull_policy: missing`). The upstream base image is only pulled by CI. |
| Losing runtime state | `data/` and `hermes-agent_postgres_data` are never touched by compose recreate. Back up `.env` and `data/config.yaml` before any version bump. |

---

## 6. Rollback

```bash
# 1. Ancestry reconnect (Task 1) — nothing to roll back; the tree never changed.
#    If the merge behaviour needs reverting, `git reset --hard 0652c00398` is safe.

# 2. Stack, back to today's verified-green pin
HERMES_FORK_IMAGE=ghcr.io/jzkk720/hermes-agent@sha256:01d6030571b3fcb09a13fc52000da7433b634fb777c8deaa1448e06acda18da3 \
  docker compose -f docker-compose.upstream.yml up -d --force-recreate --remove-orphans

# 3. .env, from the backup this session left behind
cp .env.bak-pin-20261130-145128 .env

# 4. Config, if a schema migration ran
cp data/config.yaml.bak-20261130 data/config.yaml
```

Known-good image ids for this host: `sha256:01d6030571…` (current, stamp `0.23.1+6533.g0652c00`)
and `sha256:652821ec93…` (previous, stamp `0.23.1+6529.g9a57093`).

---

## 7. Answer to "does 9119 still work?"

**Yes, verified live on the current image, and nothing in the upgrade path touches it.**
Three independent confirmations:

1. **The port is not a fork hack.** `hermes_cli/web_server.py` defaults `port: 9119` and
   upstream's `hermes_cli/subcommands/dashboard.py` declares `--port` default `9119`. Both
   compose lanes publish `127.0.0.1:9119:9119` and healthcheck `9119/api/status`.
2. **The flags the compose command uses still exist upstream.** `_add_server_runtime_args()`
   adds `--host`, `--port`, `--skip-build`, `--isolated`; the `dashboard` parser adds
   `--no-open`. The fork's command is `["dashboard","--host","0.0.0.0","--port","9119","--no-open"]`
   — every flag is still declared.
3. **The live probe passes after the repin.** `200`, `config_version 53/53`,
   `gateway_running true`, all three platforms `connected`; `/api/config` without credentials
   returns `401`, so the basic-auth gate still protects the non-loopback in-container bind.

Two things to keep an eye on, neither of which is a break:

- Upstream is **mid-refactor** here: `dashboard` moved to `hermes_cli/subcommands/dashboard.py`,
  and `hermes serve` is now the headless sibling the Desktop app spawns. The flags are stable,
  but `main`'s `main_dashboard.py` has a "multiplex: one backend per host" attach path that
  can exit `78` on an explicit `--port` conflict. The compose container is isolated, so it
  does not hit this today — re-check it if the container ever shares a host network.
- `hermes-web` binds `0.0.0.0` **inside** the container and `127.0.0.1` **outside**, which is
  what makes Docker's port forwarding work while staying off the LAN. Keep that split.

---

## 8. Working-tree housekeeping

Untracked and not part of any commit:

```
.github/copilot-instructions.md
.github/instructions/mermaid.instructions.md
.graphifyignore
graphify-out/
docs/plans/007-upstream-sync-20261116.md      ← older plan, deliberately left untracked
docs/plans/2026-07-20-fork-sync-ghcr-maintenance-plan.md
```

Decide per file: commit the `.github/` customizations and `.graphifyignore` if they should
travel with the repo; leave `graphify-out/` and the superseded plan untracked.

Local, gitignored, **must survive**: `.env` (now repinned), `.env.bak-pin-20261130-145128`
(now ignored by the `.env.bak*` rule added this session), `data/`, `data/.env`,
`data/config.yaml`.

---

## 9. Execution order

```
Task 1 (ancestry)  ──►  Task 2 (tool)  ──►  Task 4 (merge)  ──►  Task 5 (CI + pin)
                                                        │
                                                        ├──►  Task 3 (4 conflicts)  ──►  Task 6 (smoke)
                                                        └──►  Task 7 (record)
```

Tasks 1 and 2 are independent and can land first; neither touches runtime behaviour. Task 3
must land inside Task 4's merge branch. Tasks 5 and 6 are the only steps that touch the
running stack.
