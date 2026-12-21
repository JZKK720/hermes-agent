# Plan 013 — Upstream sync to `v1.0.8` and GHCR revision

Status: **complete — merged as PR #13 (`cff15ac2`), image published and deployed**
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
`lsp.enabled` True→False and `install_strategy` auto→manual. The template itself never
sets `lsp.*`, so the bump is a no-op there, and the parity gate passes.

**Correction to an earlier reading in this plan.** `pending_lsp_defaults`' docstring says
"never-stamped home", which I first read as "only applies when `_config_version` is
absent". The actual predicate is `lsp_reset_pending`, and its docstring is explicit: *"An
explicit old stamp is not consent, even if the migration could not finish."* It returns
True for **any** `_config_version < 60`. So a stamped v54 config is reset too.

That is what happened on deploy: the deployed `data/config.yaml` went from
`_config_version: 54` to `60` and now reads

```yaml
lsp:
  enabled: false
  install_strategy: manual
```

Background language servers are therefore **off** in the running stack. That is upstream's
intended v60 default (the old `True`/`auto` pair was its default, not a deliberate opt-in).
If the previous behaviour is wanted, opt back in explicitly:

```bash
docker exec hermes-web hermes config set lsp.enabled true
docker exec hermes-web hermes config set lsp.install_strategy auto
```

This is a real, user-visible behaviour change carried by the sync — not a side effect of
the template edit, which only affects first-boot homes.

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
| `v1.0.8-134.gcff15ac` | `sha256:bb637a09…94aec` | **current**; equals `latest`, `main`, `sha-cff15ac` |
| `v1.0.6-130.g2e11a6a` | `sha256:c69063c4…9c01` | previous `latest` |
| `v1.0.6-129.gb4eb67b` | `sha256:2fcb52b2…42b2` | the old compose pin |
| `sha-aa4f01a` | `sha256:68bb4f06…ff664` | what the containers ran before this sync |

Before this sync three drifts existed at once: the running containers were on
`sha-aa4f01a`, the compose pins named `v1.0.6-129.gb4eb67b`, and the repo tree was ahead of
both. All three are now on `v1.0.8-134.gcff15ac`.

Note the tag name also proves the fix in §8's third open item: the stamp reads `1.0.8`,
so the published identity finally names the release the tree contains. The `1.0.6`
prefix on the two older tags was the mislabel.

### Steps (all executed)

1. **Push and merge the sync branch** — `sync/upstream-20261221` (131 ahead / 0 behind
   `v1.0.8`) as a *merge* commit, never a squash, so the upstream ancestry survives.
   This is the failure mode that cost PR #11 its ancestry and produced the bogus
   "261 conflicts" reading. → **PR #13, merged `cff15ac2`**; `git merge-base
   --is-ancestor v1.0.8 origin/main` → exit 0.
2. **Let `fork-ghcr-publish.yml` build.** It triggers on push to `main`; the workflow
   derives the version tag from the install stamp (`scripts/releases/distance.py`).
   → push trigger fired (run `50757175044`, success) and published
   `v1.0.8-134.gcff15ac` + `sha-cff15ac`, both `sha256:bb637a09…794aec`.
3. **Pin the published digest** in every place that carries it — one commit
   (`a25fa81a72`): the three compose lanes, `tests/deploy/test_compose_image_pin.py`,
   `test_compose_security.py`, `test_deploy_security_migrations.py`, the two deploy
   scripts (which hardcode the image rather than inheriting the compose default),
   `README.md`, `INSTALL.md`, and the instruction/skill docs that quote the pin.
4. **Deploy** with the pinned fork-image lane:
   ```bash
   docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
   ```
   → succeeded after repairing the corrupt `data/config.yaml` (§7).
5. **Smoke test** → §7, all green.

### Data that must be preserved

`data/.env`, `data/config.yaml`, `data/memories/`, `data/sessions/`, the `postgres_data`
volume, and the `open-design-data`-style sidecar volumes. The `security-migrate` one-shot
service mounts `./data` first and blocks the hermes services unless the effective
credential/policy state is secure — it is additive and must not be bypassed. Note the
runtime migrated `data/config.yaml` from `_config_version: 54` to `60` on first boot; see
§3a for the LSP reset that came with it.

## 7. Smoke test — executed

The stack was deployed and verified on 2026-12-21.

```bash
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
```

| Check | Result |
|---|---|
| Image in all three containers | `v1.0.8-134.gcff15ac@sha256:bb637a09…794aec` |
| `hermes --version` in the image | `v1.0.8+134.gcff15ac`, upstream `cff15ac2` |
| Dashboard `/api/health` | `{"ok":true,"version":"1.0.8","displayVersion":"1.0.8+134","commit":"cff15ac2…"}` |
| API `/health` | `{"status":"ok","platform":"hermes-agent","version":"1.0.8"}` |
| API `/v1/models` | `200` |
| Fork-only `/v1/audio/speech` | `200`, 11,232 bytes, `audio/mpeg` |
| Fork-only `/v1/audio/transcriptions` | `400` (route exists — not `404`) |
| Weixin | catalog plugin `weixin 2.0.3`, enabled in both containers |
| Containers | gateway healthy, web healthy, postgres healthy |

### Two pre-existing defects surfaced during deploy

**The `security-migrate` preflight refused `data/config.yaml`.** The file contained
`enabled: trueplatform_toolsets:` — a missing newline, so the YAML did not parse
(`ScannerError: mapping values are not allowed here`, line 665). Neither
`docker/migrate-deployment-security.py` nor `docker/hermes-config.yaml` writes that key,
so a runtime config writer appended `platform_toolsets` without a trailing newline. The
previous image never parsed the file at startup; the new preflight does, which is why a
latent corruption became a hard stop. Repaired; the config now parses with 71 top-level
keys. The runtime then migrated it from `_config_version: 54` to `60`, which disabled
LSPs as described in §3a.

**A stale `HERMES_FORK_IMAGE` in the untracked root `.env`** pinned the stack to
`sha-aa4f01a`. Because `.env` is gitignored it never followed the compose default, so the
running containers stayed nine days behind the repo's own pin — the drift in §6 item 1.
Removed, so the compose default now governs the routine path as the skill prescribes.

### Known pre-existing warnings (not regressions)

- `hermes_state` reports `/opt/data/*.db` on a cross-VM filesystem (`virtiofs`/`9p`) and
  falls back to `journal_mode=DELETE` for the non-WAL databases. This is the documented
  consequence of a host bind mount on Docker Desktop, not a sync regression.
- Weixin logs `Session expired; re-authenticate with QR login` — the stored token is
  stale. That is the `errcode=-14` path the `weixin-reconnect` skill covers; it needs a
  manual QR re-scan and is unrelated to the image upgrade.
- Three MCP servers (`codegraph`, `xerj`, `wigolo`) fail to start because their
  executables are absent inside the container; they park without retrying.

## 7bis. Original smoke-test commands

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
  Upstream moved Weixin out of core, and the deployed stack now runs the catalog plugin
  `weixin 2.0.3` — verified enabled in both containers. The fork's 566-line
  `gateway/platforms/weixin_qr_session.py` plus its dashboard wiring is therefore
  duplicated maintenance: the plugin already reads the same
  `weixin/accounts/<id>.json` interchange format, so retirement is a wiring change, not a
  data migration. Also note the currently stored token is expired; a QR re-scan is needed
  whether or not this cleanup happens.
- **Revisit the `--all-extras` choice at the next sync.** It made the fork's voice extras
  redundant, which is good, but it also means the image now bakes every non-opt-in extra.
  Watch the image size budget.
- **The version-tag naming item is resolved.** `v1.0.8-134.gcff15ac` proves the stamp now
  names the release the tree contains; the `1.0.6` prefix on the older tags was the
  mislabel. Keep watching that the prefix tracks the highest reachable release tag.
- **Fix the config writer that broke the YAML.** A runtime writer appended
  `platform_toolsets` without a trailing newline, which only surfaced once the
  `security-migrate` preflight started parsing the file. Worth finding, because the next
  append can corrupt a different key just as silently.
