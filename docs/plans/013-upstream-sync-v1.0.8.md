# Plan 013 — Upstream sync to `v1.0.8` and GHCR revision

Status: **merge executed on `sync/upstream-20261221`; image re-pin pending a CI build**
Scope: fork `JZKK720/hermes-agent` ⇄ upstream `NousResearch/hermes-agent`, plus the
three-container Docker Compose stack running the fork GHCR image.

Every number below was measured with git in this session, not recalled.

---

## 1. Where the fork stood before this sync

| Fact | Value |
|---|---|
| Sync base (merge-base of fork and upstream) | `bfc3c81caa` = **tag `v1.0.6`** (2026-12-16) |
| Fork-only commits | **130** (non-merge: 105 files, +18,444 / −78) |
| Upstream commits since the base | **2,578** to `v1.0.8`; **2,791** to `upstream/main` |
| Newest upstream release | **`v1.0.8`** (`a6a705983d`, 2026-12-19) |
| `upstream/main` past `v1.0.8` | **213** commits |

The local worktree had drifted from its own remote: local `main` was `07304d4b`
(2026-12-12) while `origin/main` was `2e11a6ad` (2026-12-18). Local `main` was a strict
ancestor of `origin/main`, so it was fast-forwarded (0 ahead / 12,815 behind) before any
analysis. All figures above are post-fast-forward.

## 2. Conflict surface

`git merge-tree --write-tree` predicted, and the merge then produced, **exactly one
conflicted file** for `v1.0.8`:

| File | Fork delta | Upstream delta | Outcome |
|---|---|---|---|
| `Dockerfile` | +10 / −1 (voice extras) | +20 / −47 (`--all-extras`) | **conflict**, resolved |
| `README.md` | +8 / −0 (Voice Runtime Model) | +72 / −41 | auto-merged |
| `gateway/platforms/api_server.py` | +233 / −2 (OpenAI audio API) | +20 / −25 | auto-merged |
| `tests/hermes_cli/test_web_server.py` | small | small | auto-merged |

Only **4** of the fork's 105 files overlap upstream at all, and there were **zero
add/add path collisions** across 84 fork-added and 632 upstream-added files. Upstream
never touched `docker/`, `docker-compose*.yml`, or `docker/stage2-hook.sh` in this window,
which is why the whole deployment wrapper survived untouched.

Merging `upstream/main` instead of the tag would have added only one extra conflict
(`README.md`) while pulling in 213 unreleased commits. See §5 for why the tag is still
the better target.

### The one conflict, resolved

Upstream replaced the hand-picked `--extra` list with `pm.build_env --all-extras`.
`--all-extras` selects every declared extra **except `opt-in-extras` (`kittentts`)**, so
it is a strict superset of the 14 extras the fork baked — verified by listing the extras
that exist in `v1.0.8`'s `pyproject.toml` and confirming none of the fork's 14 is opt-in.
The fork's `--extra voice --extra edge-tts --extra piper` lines were therefore **dropped
as redundant**, not as a behaviour change, and a two-line fork note was kept beside the
`RUN` so the voice requirement is not silently lost in a later merge.

## 3. Defects this sync would otherwise have shipped

### 3a. `_config_version` 59 → 60 (caught by `tests/deploy`)

`docker/hermes-config.yaml` is force-copied to `data/config.yaml` on first container start
and is asserted against `cli-config.yaml.example` by
`tests/deploy/test_compose_security.py::test_deployment_template_uses_current_config_schema`.
Upstream bumped the schema to 60, so the template failed the gate.

v60 is an **LSP-defaults migration**, not a new required field: `_LSP_DEFAULTS` resets
`lsp.enabled` True→False and `install_strategy` auto→manual, but only for a home whose
config is *never-stamped* (`pending_lsp_defaults` matches the old values). The deployed
`data/config.yaml` carries `_config_version: 54` and `lsp.enabled: true`, so it is
already stamped and keeps its explicit opt-in. The template itself never sets `lsp.*`,
so the bump is a no-op there. Template bumped to 60; all 129 deploy tests pass.

### 3b. Stale `install-stamp.json` blocked the whole PM toolchain

An untracked, gitignored `install-stamp.json` left over from the last **container** build
declares `"distribution": "docker"`. `pm/runtime.py::_resident_runtime` reads that and
demands a packaged PM runtime, which a source checkout does not have, so every
`activate` / `pm install` / `hermes pm` call aborted with
`pm-runtime: packaged PM runtime is missing`. Removing the artifact let
`setup-hermes.ps1` bootstrap normally. This is a local footgun, not a merge defect, but it
bites every time the tree is used after a `docker build` with the stamp left behind.

### 3c. The dev venv is not the test environment

`.venv` in the tree is a stale manual venv (May 2026). PM keeps generations in
`%LOCALAPPDATA%\hermes\installs\<hash>\environments\<hash>\venv`, and the **test**
environment is yet another one built by `scripts/run-in-hermes-env`. Running
`.venv\Scripts\python.exe -m pytest` directly produces ~48 failures and ~80 errors that
are pure environment skew (`ModuleNotFoundError: No module named 'certifi'`), not
regressions. Always use `scripts/run_tests.sh`.

## 3bis. Verification actually performed

Baseline and merged trees were compared directly, at `origin/main` in a throwaway
worktree, running the identical test set in the PM-managed test environment
(`gen-7b068b6b…`, `certifi 2026.11.20`, `pytest 9.1.1`):

| Suite | Baseline `origin/main` | Merged + cherry-pick |
|---|---|---|
| `tests/deploy` | 129 passed, 5 skipped | 129 passed, 5 skipped |
| weixin QR session + import boundary | 13 passed | 13 passed (stable over 4 runs) |
| `tests/gateway/test_api_server.py` | pass | pass |
| `tests/hermes_cli/test_web_server.py` | 2 failed | 2 failed (**identical**) |
| `tests/agent/test_redact.py` | — | 315 passed |

The only two failures are pre-existing at `origin/main` and are catalog drift, not
regressions: the tests still request `google/gemini-2.5-flash`, which upstream's catalog
has retired (`Similar models: google/gemini-3.5-flash, …`). They fail identically on the
unmerged tree, so this sync neither caused nor is expected to fix them.

One extra weixin failure appeared once under full-suite load and did not reproduce: the
test passes in isolation, across the 13-test file, and over repeated runs. It is a timing
flake in a QR-polling test, not a regression.

## 4. Feature-integrity findings

### 4a. Weixin left upstream core; the fork still carries it

Upstream moved Weixin out of core into the official **catalog plugin**
(`plugin-catalog/weixin.yaml`, `NousResearch/hermes-official-plugins`, default on
`>=0.24.0`), with `hermes_cli/left_core_migration` migrating existing homes. Upstream's
tree contains **no** weixin adapter — only docs, the catalog entry, and the migration.

The fork's Weixin pieces are untouched by upstream and survive intact:

- `gateway/platforms/weixin_qr_session.py` (566 lines) — the dashboard QR session manager
- `hermes_cli/web_server_messaging.py::_weixin_qr_manager` — lazy loop binding
- `hermes_cli/web_routers/messaging.py` — the onboarding routes
- `.github/instructions/weixin-channel-diagnostics.instructions.md`, `weixin-reconnect` skill

This is the single largest **strategic** item on the fork: it duplicates, in core, what
upstream now ships as a maintained plugin. Nothing breaks today (the QR session manager is
a standalone module that does not import the adapter), but the fork is maintaining a
parallel implementation. See §6.

### 4b. The fork's OpenAI audio API is genuinely fork-only

`gateway/platforms/api_server.py` gained 233 lines adding `/v1/audio/speech` and
`/v1/audio/transcriptions`. Upstream has **none** of these routes. The auto-merge kept them
while taking upstream's refactors of the same file; verified after the merge that both
routes and handlers are present.

### 4c. Fork code upstream never touched in this window

Confirmed unchanged upstream: `weixin_qr_session.py`, `plugins/platforms/weixin/adapter.py`,
`docker/entrypoint.sh`, `docker/stage2-hook.sh`, `hermes_cli/model_assignment.py`,
`hermes_cli/web_models.py`, `web/src/lib/api.ts`, `web/src/pages/ChannelsPage.tsx`.
This is why last sync's hidden TS2322 did not recur: upstream changed only 7 files under
`web/src` (plugins/backend-migration/i18n), none of them messaging.

## 5. Cherry-pick assessment — and the answer

**Do not cherry-pick upstream into the fork.** The direction that works here is
`git merge` upstream into the fork, for four measured reasons:

1. The conflict count is tiny — **1** for `v1.0.8`, **2** for `upstream/main`. A 131-commit
   replay would re-resolve far more by hand.
2. Fork patches are **additive** (new routes, new files, guards in files upstream rarely
   touches); upstream changes are **structural** (module moves, refactors). Additive
   patches survive a merge and must be re-authored after a rebase — exactly what Plan 006
   recorded.
3. A rebase destroys blob identity, so `git cherry` stops being a reliable audit of
   "already upstream" vs "genuinely fork-only". The merge keeps that audit clean.
4. 130 of 131 fork commits touch zero upstream-changed files. There is nothing to replay.

**What *is* worth cherry-picking** is narrower and was evaluated per commit. The 213
commits between `v1.0.8` and `upstream/main` contain real security fixes whose vulnerable
code *does* ship in `v1.0.8`:

| Commit | What | Verdict |
|---|---|---|
| `9fcff9e4e8f` | approvals: linear-time recipient token extraction (no length-cap ReDoS bypass); `approval/tool_policy.py` + test | **Not applicable** — see below |
| `e787a115ae3` | Slack `xoxc`/`xoxd`/`xoxe` tokens now masked (xoxc+xoxd is a full signed-in browser session); `agent/redact.py` + 3 files | **Cherry-picked** — `8bee9c6b80d` |

The approval fix turned out **not to apply**: `approval/tool_policy.py` does not exist
at `v1.0.8` (`git cat-file -e v1.0.8:approval/tool_policy.py` → absent); upstream created
that module *after* the tag. The vulnerable code is therefore not in this tree, and the
cherry-pick was aborted rather than forcing a module the fork does not have.

The Slack fix was needed: our tree still carried only `r"xox[baprs]-…"`, so `xoxc`
(browser client), `xoxd` (session cookie, URL-encoded) and `xoxe` (rotation) tokens
passed through unredacted. Verified after the cherry-pick that all four families now mask,
and `tests/agent/test_redact.py` passes (315 tests).

Everything else that touches a fork-only file is
cross-cutting by construction — only 5 post-tag commits touch any of the 105 fork files,
and the two that touch `api_server.py` (`66b91067d09`, `d5256477fa2`) each rewrite 50+
files across the approval/connector and replay/turn pipelines. Those are not isolated
fixes and must not be cherry-picked; they arrive with the next sync.

**Recommendation:** land the `v1.0.8` merge (done), cherry-pick the Slack masking fix
(done), and let the remaining 211 commits arrive wholesale at the next tag rather than
pulling `upstream/main` now.

## 6. GHCR revision plan

### Current published state

| Tag | Digest | Notes |
|---|---|---|
| `v1.0.6-130.g2e11a6a` | `sha256:c69063c4…9c01` | **newest**; equals `latest`; built from `origin/main` |
| `v1.0.6-129.gb4eb67b` | `sha256:2fcb52b2…42b2` | the **current compose pin** |
| `sha-aa4f01a` | `sha256:68bb4f06…ff664` | what the **running containers** use (9 days old) |

Three drifts exist at once and need not be fixed together:

1. **Running containers** (`hermes-gateway`, `hermes-web`) still run `sha-aa4f01a`.
2. **Compose pins** name `v1.0.6-129.gb4eb67b`, one build behind `latest`.
3. **The repo tree** is now the `v1.0.8` merge, which no image represents at all.

### Steps

1. **Push and merge the sync branch** — `sync/upstream-20261221` (131 ahead / 0 behind
   `v1.0.8`) as a *merge* commit, never a squash, so the upstream ancestry survives.
   This is the failure mode that cost PR #11 its ancestry and produced the bogus
   "261 conflicts" reading.
2. **Let `fork-ghcr-publish.yml` build.** It triggers on push to `main`; the workflow
   derives the version tag from the install stamp (`scripts/releases/distance.py`), so
   the pushed tree will stamp as a `1.0.8+<distance>.g<sha>` identity and tag
   accordingly. Dispatch manually from the Actions tab if the push trigger does not fire
   (recorded in the workflow as historically unreliable on this fork).
3. **Read the published digest** from the run's step summary, then pin **all four**
   places in one commit:
   - `docker-compose.yml` (both hermes services)
   - `docker-compose.upstream.yml` (both hermes services)
   - `docker-compose.windows.yml` (both hermes services)
   - `tests/deploy/test_compose_image_pin.py::EXPECTED`
   - `README.md` "Voice Runtime Model" paragraph
4. **Deploy** with the pinned fork-image lane:
   ```bash
   docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
   ```
5. **Smoke test** (see §7).

### Data that must be preserved

`data/.env`, `data/config.yaml`, `data/memories/`, `data/sessions/`, the `postgres_data`
volume, and the `open-design-data`-style sidecar volumes. The `security-migrate` one-shot
service mounts `./data` first and blocks the hermes services unless the effective
credential/policy state is secure — it is additive and must not be bypassed. Note the
deployed `data/config.yaml` is at `_config_version: 54`; the runtime migrates it forward
on boot, and v60's LSP reset will **not** clear its `lsp.enabled: true` because the file
is already stamped.

## 7. Smoke test

```bash
# 1. Compose files resolve to the new pin
docker compose config | grep hermes-agent
docker compose -f docker-compose.upstream.yml config | grep hermes-agent

# 2. Containers healthy after recreate
docker compose -f docker-compose.upstream.yml ps

# 3. Dashboard and API respond (127.0.0.1-bound by design)
curl -fsS http://127.0.0.1:9119/api/health
curl -fsS -H "Authorization: Bearer $API_SERVER_KEY" http://127.0.0.1:8642/health

# 4. The fork's own surface still works
curl -fsS -H "Authorization: Bearer $API_SERVER_KEY" http://127.0.0.1:8642/v1/audio/speech \
  -H 'Content-Type: application/json' \
  -d '{"model":"tts-1","input":"ping","voice":"alloy"}' --output /tmp/ping.mp3

# 5. Weixin still connects (no errcode=-14 in the gateway log)
docker compose logs --tail 80 hermes-gateway | grep -iE 'weixin|session expired'

# 6. The version stamp is a real identity, not "unknown"
docker exec hermes-gateway hermes --version
```

## 8. Open strategic items (not in this sync's scope)

- **Retire the fork's core Weixin QR implementation in favour of the catalog plugin.**
  Upstream now owns that code, and the fork's 566-line session manager plus its dashboard
  wiring is duplicated maintenance. Needs a migration note for existing credentials
  (`weixin/accounts/<id>.json` is already the interchange format the plugin reads).
- **Revisit the `--all-extras` choice at the next sync.** It made the fork's voice extras
  redundant, which is good, but it also means the image now bakes `kittentts`'s sibling
  extras the fork never asked for. Watch the image size budget.
- **The `v1.0.6-130.g2e11a6a` tag proves the naming scheme does not track the release.**
  The stamp says `1.0.6` while the tree contains `v1.0.8`; after this sync the tags should
  read `1.0.8`. If they do not, the base-version resolution in the stamp step is worth a
  look before the next sync muddies it further.
