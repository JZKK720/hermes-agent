# Hermes Fork Upgrade — 2026-11-30 Sync Plan

Status: **merge executed and verified on branch `chore/restore-upstream-ancestry`; local stack
still on the previous (green) pin — re-pin after CI builds the merged tree**
Scope: fork `JZKK720/hermes-agent` ⇄ upstream `NousResearch/hermes-agent`, and the local
three-container Docker Compose stack that runs the fork GHCR image.

> **Read this first.** An earlier reading of this repo said the fork was `97 ahead / 6430
> behind` with **261 merge conflicts**. That was an artifact of the squash-merge in PR #11:
> it threw away the upstream ancestry, so `git merge-base` picked a commit 13 days older than
> the last real sync. Measured against the **true** sync point the fork is
> **97 ahead / 4703 behind with exactly 4 conflicts** merging `upstream/main`, and **1
> conflict** merging the released tag `v0.23.5`.
> Do not plan a merge off the 261 number.

---

## 0. State verified by this session

Everything below was measured on 2026-11-30, not recalled.

### 0a. Executed and deployed: `v0.23.5` is live

PR **#12** merged with `--merge` (not squash) as `a775dba28e`, so the restored ancestry
**survived the GitHub merge** — verified: `git merge-base --is-ancestor v0.23.5 HEAD` → exit 0.

Commits on `main`:

| Commit | What |
|---|---|
| `8361266698` | `.env.bak*` ignore rule + this plan |
| `8561b1a760` | **ancestry reconnect** — tree byte-identical, adds the `081e8d9b75` parent edge |
| `6a5dfd023f` | **merge** upstream `v0.23.5` (`a428f5344f`), 1 conflict resolved |
| `72a71fac9b` | this plan, with the executed results |
| `a775dba28e` | PR #12 merge commit |
| `c2960e7354` | plan update |
| `99892f2442` | **`fix(web)`**: the TS2322 the textual merge could not see |

CI run **`46374573543`** (success) published
`ghcr.io/jzkk720/hermes-agent@sha256:2f14c2ca…`, stamp **`0.23.5+104.g99892f2`**,
`baseVersion 0.23.5`, `dirty: false`, `revision` == `99892f2442`. That digest is **deployed**.

### 0b. The first build failed — a conflict git could not flag

Run `46373514857` died in the frontend stage:

```
src/pages/ChannelsPage.tsx:770:21 - error TS2322:
Type '() => Promise<MessagingPlatform[] | undefined>' is not assignable
to type '() => Promise<void>'.
```

Both sides changed `ChannelsPage.tsx` in **different regions**, so `merge-tree` reported it
clean and the merge auto-resolved it. But `v0.23.5` changed `load()` to resolve the platform
list while the fork's `WeixinOnboardingPanel` still declared `onChanged: () => Promise<void>`
— the two sibling panels already used `Promise<unknown>`. Textually clean, type-broken.

**A clean `merge-tree` is not proof the tree compiles.** The image build is the only gate that
catches this class, which is why Task 5's CI step is not optional. Fixed in `99892f2442`.

### 0c. Post-deploy smoke — all green on `v0.23.5`| Probe | Result |
|---|---|
| `docker compose ps` | 3/3 healthy; gateway `FailingStreak 0` |
| running image | `sha256:2f14c2ca…` == pinned digest |
| `hermes --version` | `v0.23.5+104.g99892f2 (2026.9.24) · upstream 99892f24` |
| `Config.Cmd` | `["gateway","run"]` / `["dashboard","--host","0.0.0.0","--port","9119","--no-open"]` |
| `9119/api/status` | **200**; `version 0.23.5`, `config 54/54`, gateway `running`, 3/3 platforms `connected` |
| `8642/health` | 200 |
| `POST /v1/chat/completions` | real completion, `"V0235-OK"` |
| `POST /v1/audio/speech` | **200**, 11,232 B, `audio/mpeg` (fork-only route intact) |
| `9119/api/config` no creds | **401** (auth gate alive) |
| `_config_version` on disk | **54** (migrated from 53) |
| `prompt_caching.cache_ttl` | **`5m` preserved** — the pin survived the migration |
| `docker port hermes-postgres` | `127.0.0.1:5433` |
| `port: 8789` drift grep | clean |
| `/opt/data` owner | `10000:10000` |
| runtime state | `state.db` 21,602,304 B; 16 sessions; 36 skills; 4 memories; postgres `select 1` → 1 |
| `hermes plugins list` | `weixin-platform … bundled` — the fork's copy, not the catalog one |

| Measure | Before | After |
|---|---|---|
| commits behind `upstream/main` | 6,430 | **619** |
| merge-base vs upstream | `abeeef4d49` (2026-11-13, **stale**) | `081e8d9b75` (true sync point) |
| `v0.23.5` an ancestor | no | **yes** |
| conflicts merging `v0.23.5` | **205** | **1** (resolved) |
| version stamp `python -m scripts.releases.distance` | `0.23.1+6533.g0652c00` (wrong base tag) | **`0.23.5+100.g6a5dfd0`** |
| release tags reachable | up to `v2026.9.21` | up to **`v2026.9.24`** |
| `_config_version` | 53 | **54** (upstream bump; see 0c) |

Gates that passed on the merged tree:

| Gate | Result |
|---|---|
| `python -m compileall -q hermes_cli gateway agent tools plugins` | exit 0 |
| `docker compose -f <each of 3 lanes> config --quiet` | 0, 0, 0 |
| `scripts/run_tests.sh tests/gateway/test_api_server.py tests/gateway/test_api_server_redact_error_text.py` | **120 passed, 0 failed** — matches plan 008's baseline exactly |
| `scripts/run_tests.sh` weixin suite + `tests/hermes_cli/test_web_server.py` | 252 passed, **3 failed**, 5 skipped |
| fork-only symbols after merge | `normalise_ilink_base_url` ×3, `/v1/audio/speech` ×3, `WeixinOnboardingStart` ×3, `startWeixinOnboarding` ×2 — all survived |

The `8789` count in `docker-compose.upstream.yml` is 1 and it is a **comment** describing its
removal, not a port.

### 0e. The 3 test failures are pre-existing, not merge damage

`tests/gateway/test_weixin_qr_session.py::TestWeixinQRSessionManagerBackgroundTask` fails 3
tests. Proven pre-existing by running the identical command on `HEAD^1` (the tree before the
merge) in a detached worktree: **same 3 failures**.

Cause: `weixin_qr_session.py` logs `weixin QR: failed to render PNG: No module named 'qrcode'`
— the **test venv** does not install the `messaging` extra, and `qrcode==7.4.2` is declared
only under `messaging` / `dingtalk` / `feishu` in `pyproject.toml`. The **production image is
fine**: `Dockerfile` installs `--extra messaging`, and
`docker exec hermes-gateway python3 -c "import qrcode"` resolves
`/opt/hermes/.venv/lib/python3.14/site-packages/qrcode/__init__.py`. (A probe using
`qrcode.__version__` reports `AttributeError` because 7.4.2 has no `__version__` attribute —
that is a bad probe, not a missing package.)

Do not "fix" this by adding `qrcode` to core dependencies: that widens the core surface for a
test-environment gap. Fix the test environment (add `messaging` to the test extra list) or
skip those three on a venv without it.

### 0f. The 53 → 54 migration is behaviour-preserving for this host

`v0.23.5` bumps `_config_version` to 54. `_migrate_to_54` only drops
`prompt_caching.cache_ttl: 5m` when that line is byte-identical to the installer template
(`_TEMPLATE_CACHE_TTL_LINE` requires the trailing comment
`# use "1h" for long sessions with pauses between turns`). This host's `data/config.yaml`
carries the bare line:

```yaml
prompt_caching:
  cache_ttl: 5m
```

so `seeded=False`, the pin is **kept**, and the migration only prints a notice. No prompt-cache
cost change. If that comment were present, the migration would delete the pin and move the
session to `auto` (1h human-paced / 5m machine-paced) — check this again on any future bump.

### 0g. Pre-merge baseline (for contrast)

| Fact | Value | How |
|---|---|---|
| Local `main` == `origin/main` | yes, both `0652c00398` | `git rev-list --left-right --count main...origin/main` → `0  0` |
| Last real upstream sync | `081e8d9b75` (2026-11-13 20:52 -0800) | second parent of the discarded merge `d821d85008` |
| Commits behind upstream (true) | **4,703** | `git rev-list --count 081e8d9b75..upstream/main` |
| Commits behind (as git reported) | 6,430 | inflated by the §2 bug |
| Fork-only commits since true sync | 97 (85 `git cherry` `+`, 0 `-`) | `git rev-list --count 081e8d9b75..origin/main` |
| Merge conflicts (true base, `upstream/main`) | **4 entries / 3 files** | `git merge-tree --merge-base=081e8d9b75` |
| Merge conflicts (true base, `v0.23.5`) | **1 entry / 1 file** | same |
| Merge conflicts (wrong base) | 261 entries / 242 paths | `git merge-tree` with `abeeef4d49` |
| Config schema | `_config_version` 53 on disk, both images | `DEFAULT_CONFIG` read inside each image |
| Upstream head | `64a0dbbced` (2026-11-29) | `git log -1 upstream/main` |
| Upstream release line | `v0.23.5` published 2026-11-28 (Docker Hub `latest` = same digest) | Docker Hub v2 API |
| Fork GHCR image from `main` | `sha256:01d6030571…`, stamp `0.23.1+6533.g0652c00` | `python scripts/ghcr_tags.py --digest sha-0652c00` + `install-stamp.json` |
| Upstream on GHCR | **does not exist** — 401 | `python scripts/ghcr_tags.py --repository nousresearch/hermes-agent` |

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

### Task 1 — Land the ancestry reconnect on `main` — **EXECUTED**

Done on branch `chore/restore-upstream-ancestry` as `8561b1a760` (parents
`8361266698` + `081e8d9b75`, tree identical to its first parent — `git diff --stat HEAD^1 HEAD`
is empty). What remains is the PR and the merge style:

- [ ] **Step 1: Push and open the PR**

```bash
git push -u origin chore/restore-upstream-ancestry
gh pr create --repo JZKK720/hermes-agent --base main \
  --title "chore: sync fork with upstream v0.23.5 and restore the dropped ancestry" \
  --body-file /tmp/body.md
```

- [ ] **Step 2: Merge with `--merge`, never `--squash` or `--rebase`**

```bash
gh pr merge --merge --delete-branch
```

A squash has no parent edge to keep, so it would reproduce the exact bug these commits fix.
This is the one merge-style decision that matters on this repo.

- [ ] **Step 3: Re-measure from the merged `main`**

```bash
git checkout main && git pull --ff-only
python scripts/fork_sync_facts.py
```

Expected: `merge-base = 081e8d9b75`, `commits behind upstream = 619`,
`fork-only patches = 97 '+'  0 '-'`, `merge conflict-free = YES`.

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

### Task 3 — Resolve the 4 real conflicts — **EXECUTED for v0.23.5 (1 conflict)**

Merging the **released tag `v0.23.5`** collides in exactly one file. The other three conflicts
below only appear when merging `upstream/main`, because the weixin plugin deletion
(`880c95e7fa`) and the docs rewrite landed after the tag.

- [x] **`hermes_cli/web_routers/messaging.py` — RESOLVED**

Both sides kept; verified against source that every name exists:

```python
from hermes_cli.catalog_platform_listing import (
    available_catalog_platforms, install_catalog_platform, platform_list_signature,
)
from hermes_cli.config import OPTIONAL_ENV_VARS, get_env_path, redact_key
...
from hermes_cli.web_models import (
    MessagingCatalogInstall, MessagingPlatformUpdate, TelegramOnboardingApply, TelegramOnboardingStart,
    WhatsAppOnboardingApply, WhatsAppOnboardingStart, WeixinOnboardingApply, WeixinOnboardingStart,
)
```

`redact_key` still exists upstream (`hermes_cli/config.py:2719` in `v0.23.5`), and the
`WeixinOnboarding{Start,Apply}` models are fork additions that are still present.

The three conflicts that only `upstream/main` produces — keep both sides, do not pick one:

- `plugins/platforms/weixin/adapter.py` — **modify/delete**. Upstream deletes the bundled copy;
  the fork still loads it (`hermes plugins list` → `weixin-platform … bundled`) and carries 45
  lines upstream lacks (`normalise_ilink_base_url`). **Keep the file.**
- `tests/gateway/test_api_server.py` — HEAD 138 lines of fork `/v1/audio/*` tests vs upstream's
  2-line section header. **Keep both.**
- `website/docs/user-guide/messaging/weixin.md` — take upstream's plugin framing, keep the
  fork's dashboard QR "Option A" section.

- [x] **Prove nothing was lost** — on the merged tree:

```bash
git grep -c "normalise_ilink_base_url" plugins/platforms/weixin/adapter.py   # 3
git grep -c "/v1/audio/speech"        gateway/platforms/api_server.py        # 3
git grep -c "WeixinOnboardingStart"   hermes_cli/web_models.py               # 1
git grep -c "startWeixinOnboarding"   web/src/pages/ChannelsPage.tsx         # 1
```

One casualty worth knowing about: `tests/gateway/test_api_server.py::TestRedactApiErrorText`
disappears from that file because upstream moved it to
`tests/gateway/test_api_server_redact_error_text.py` (all 3 tests intact). That is why the
single-file count drops 120 → 117; running both files gives **120 passed**, the true baseline.

---

### Task 4 — Decide the target, then merge — **EXECUTED (`v0.23.5`)**

- [x] **Target chosen: `v0.23.5` (`a428f5344f`, 2026-11-27)**

The measured conflict surface decides it:

| Target | Behind | Conflicts |
|---|---|---|
| `v0.23.5` | 4,086 from the pre-merge tip | **1** |
| `upstream/main` @ `64a0dbbced` | 4,703 | 4 |

`v0.23.5` is strictly better here: it is a released tag (so catalog `requires_hermes` gates
line up with a shipped version), it avoids `v0.23.6` RC churn, and merging it collides in one
additive file instead of three. Reaching `upstream/main` later is a second, 619-commit
incremental merge — the ancestry is now correct, so that is cheap.

Merged with `git merge --no-ff v0.23.5` → `6a5dfd023f`.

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
