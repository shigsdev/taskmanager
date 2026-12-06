<instructions>

# CLAUDE.md — Coding Standards and Quality Gates

Claude Code must read and follow this file on every session. Every commit must
pass the quality gates described here. When in doubt, simpler is better — the
previous system failed because of complexity overhead.

---

## Commands (quick reference)

```bash
# Full pre-commit gate suite (11 gates — ruff, pytest, jest, playwright x3,
# bandit, pip-audit, npm-audit, docs/arch-sync, semgrep, gitleaks). Run before
# EVERY commit. Manages its own dev-bypass server (trap-cleanup on exit).
bash scripts/run_all_gates.sh

# One test file/class, quietly (coverage addopts otherwise drown the output):
python -m pytest tests/test_x.py::TestClass --no-cov -q

npm test                                          # full Jest suite

# Post-merge deploy validation, on the updated main (expects HEAD's SHA):
python scripts/validate_deploy.py --monitor-minutes 5   # 0 for doc-only

# Prod Playwright smoke (REQUIRES the cookie env — see Gotchas):
export TASKMANAGER_SESSION_COOKIE="$(tr -d '\r\n' < ~/.taskmanager-session-cookie)"
npm run test:e2e:prod

# Local dev / Phase 6: seed data, then start the bypass (port 5111).
# Always navigate with ?nosw=1 to avoid SW reload loops.
python scripts/seed_dev_data.py
python scripts/stop_dev_bypass.py                 # canonical teardown
```

## Local-dev gotchas (read before running the gates)

- **Stale dev DB → spurious 500s in Phase 6 / Playwright.** `instance/dev.db`
  doesn't auto-migrate. If `/healthz` shows `migrations: fail` or a local page
  500s, run `FLASK_ENV=development python -m flask db upgrade`. (Distinct from
  the prod healthz `migrations: fail` row below.)
- **Prod smoke needs the cookie env.** The `chromium-prod` Playwright project
  self-disables and reports "No tests found" unless `TASKMANAGER_SESSION_COOKIE`
  is set (see Commands). The value is the validator token in
  `~/.taskmanager-session-cookie`.
- **Playwright "worker process exited unexpectedly (code=3221226505)" = an
  affected Node, not a test bug (#348).** Node 24.x before 24.16 (and 25.x,
  26.0.x) bundles a libuv with a Windows loopback-connect stack-cookie bug
  (libuv#5274): every Playwright `request.*` to localhost can fail-fast the
  worker with 0xC0000409 on a random test, ~6 min into a run. Proven from a
  dump on 2026-10-08 (`docs/design/348-playwright-worker-crash.md`).
  `tests/playwright-globalSetup.js` now refuses an affected Node on Windows
  before any test runs; the fix is `winget upgrade OpenJS.NodeJS.LTS`.
  Don't chase the named test, and don't "fix" it with retries.
- **Network gates are wall-clock-capped (`124` = re-run, not a real vuln).**
  `pip-audit` (gate 6) and `npm audit` (gate 7) hit external advisory DBs
  (OSV / PyPI / npm registry) and can stall indefinitely on a transient
  network hiccup — pip-audit hung ~80 min on the OSV fetch on 2026-05-31
  with no detection. They now run under a GNU-`timeout` wall-clock cap
  (`capped_run` helper; defaults 300s / 180s, override with
  `PIP_AUDIT_TIMEOUT` / `NPM_AUDIT_TIMEOUT`). A cap breach fails the gate
  loudly (exit 124, never a silent pass) with a "transient network stall —
  re-run" hint. If you see it, just re-run; it's not a CVE. (pip-audit's
  own `--timeout` is only a per-socket read timeout, so it does NOT bound
  the total operation — the wall-clock cap is the real guard.)
- **Windows pytest teardown can fail a run with nothing broken — the gate is
  immune since #360, ad-hoc runs are not.** A post-suite `PermissionError:
  [WinError 5]` on `%LOCALAPPDATA%\Temp\pytest-of-<user>\pytest-current`
  lands in `pytest_sessionfinish` *before* pytest-cov's terminal summary — no
  `N passed` line, no coverage table, non-zero exit, with every test passing.
  Cause: `pytest-current` becomes a broken reparse point (empty
  `LinkType`/`Target`), which pytest treats as a dead symlink and
  `os.unlink`s; it can't be cleared by hand (`cmd /c rmdir` is denied too).
  Not a OneDrive problem — the temp root is in `AppData`.
  **`run_all_gates.sh` now passes its own `--basetemp`** (a per-run dir from
  `scripts/pytest_basetemp.py`, deleted afterwards), which skips the
  numbered-dir machinery, so a red pytest gate is a real red again. If you
  set `--basetemp` in `PYTEST_ADDOPTS` yourself, the gate uses yours.
  **For an ad-hoc `python -m pytest …`** on an affected machine, pass a
  basetemp yourself:
  ```
  python -m pytest tests/test_x.py --no-cov -q --basetemp="$(python scripts/pytest_basetemp.py adhoc)"
  ```
  Two traps if you hand-roll one instead: `--basetemp` deletes and recreates
  the directory it is given (dedicated subdir only), and a path inside the
  repo reds the Jest gate (its relative `**/tests/js/**/*.test.js` testMatch
  picks up the fixture `test_bug_pattern_scan.py` writes). Via
  `PYTEST_ADDOPTS`, use forward slashes — it is split with POSIX `shlex`,
  which eats `\` and turns the path relative, i.e. into the repo.
  Cite "all passed, <coverage>%" in commit trailers, not a raw count.
- **Local Playwright runs in up to 12 parallel "lanes" on throwaway LOCAL
  servers (#402/#403/#531, was 2 in #394; cap 8 → 10 → 12).**
  `run_all_gates.sh` starts one dev-bypass server per lane on
  `:5111..:5122` (lanes after the first on copies of the dev DB via
  `scripts/clone_dev_db.py`) and tears them all down on exit — nothing on
  Railway. Each Playwright worker talks only to its own lane
  (`tests/e2e/lane.js`). Gate run 8m27s → ~3m30s at 8 lanes, ~3m20s at 10.
  Knob: `PLAYWRIGHT_WORKERS=N` (1–12); `=1` is the old single-server serial
  run for a low-RAM machine, same tests. **Unset, the lane count is sized
  to the machine** (#521, `scripts/playwright_lanes.py`: 2 GB of RAM per
  lane, no more than the CPUs, at most 12 — at most 10 on Windows; a
  machine that reports neither gets 8) — 12 on the 32 GB / 12-core Mac
  mini (Playwright 187s → 134s, #531), 10 on the 32 GB Windows box (12
  failed 2 tests there, 2026-12-05), 4 on the 8 GB Mac, where 8 lanes
  swapped and each run failed a different 0–7 tests that passed alone
  (hung clicks, cleanup hooks timing out and leaking into the next test).
  16 lanes on the Mac mini failed 1 run in 6 the same way (CPU-bound, not
  RAM); GPU rendering flags didn't change that (#531). The gate prints the
  count it picked. A
  random handful of fails that pass alone = check RAM/swap before the
  tests. **The lane servers must keep
  connections open**: `run_dev_bypass.py` serves the app with waitress
  (`requirements-dev.txt`), NOT `flask run`. Werkzeug's dev server closes
  every connection, so each request parks a loopback port in TIME_WAIT —
  on it, 8 lanes ran Windows out of ports (`net::ERR_ADDRESS_IN_USE` on
  random `/goals` tests, not a test bug). On waitress 8 lanes peaked at
  ~6.7k of 16,384 in #403; by 2026-12-05 the bigger suite peaks ~10.4k at
  8 and ~11.3k at 10 on Windows — re-measure before raising its cap again.
  12 on the Mac peak at ~5k (macOS frees a closed port after ~30s, Windows
  after up to ~2 min). If you see that error, check `netstat -ano | grep -c
  TIME_WAIT` before suspecting a test. On a Windows box, `PYTEST_WORKERS`
  set to the physical-core count can beat `auto` (24 vs 32 threads on the
  i9: ~35s vs ~43s). If any lane port is already taken
  the gate refuses to start rather than reuse an unknown process —
  including a second gate run you forgot was still going.
- **Gates check only THIS checkout (#502).** Parallel sessions live in
  `.claude/worktrees/<name>` inside the main checkout. Jest skips those
  nested dirs from the main checkout (`jest.config.js` IN_A_WORKTREE) but
  runs a worktree's own tests when it IS one; `docs_sync_check` skips
  `.claude` relative to the checkout. A main-checkout Jest run lists ~70
  test files — ~140 means something is collecting a nested worktree again.
  (`tests/test_gate_worktree_isolation.py` guards both.)
- **Worktree/main trap.** If `main` gets checked out in a `.claude/worktrees/*`
  worktree, the primary repo is stuck on a feature branch and `main` looks
  "behind." Fix: `git worktree remove <path>` (or `git worktree prune` if the
  dir is gone), then `git checkout main && git merge --ff-only origin/main`.
- **CI auto-files to BACKLOG.md.** The recurring audits (#226–229) commit
  `chore(autofile): … [skip ci]` rows to the "Auto-filed by recurring audits"
  section as the github-actions bot — expect bot commits on `main`. Don't
  hand-edit the `<!-- audit-row: … -->` markers; free-text Notes/Status edits
  are preserved across re-renders.

---

## Branching Workflow (mandatory for all changes)

Never commit or push directly to `main`. All work happens on a branch,
gets tested there, and reaches `main` only through a pull request once
all quality gates pass (user decision 2026-10-25 — it replaced "merge
locally and push `main`").

1. **Create a branch from an up-to-date `main`** before writing any code:
   ```
   git checkout main && git pull --ff-only origin main
   git checkout -b feature/<short-name>
   ```
   Use a descriptive kebab-case name: `feature/jest-testing`,
   `fix/sw-cache-bump`, `docs/<topic>`, etc.

2. **Do all development on the branch.** Commit as often as
   needed — messy WIP commits are fine here.

3. **Run all quality gates** on the branch (ruff, pytest, jest,
   regression if UI changed). Everything must be green.

4. **Push the branch and open a PR:**
   ```
   git push -u origin feature/<name>
   gh pr create --base main
   ```
   The PR body says what changed and why, and carries the gate results
   (the same summary as the commit trailer).

5. **Merge the PR**, then bring the local `main` up to date:
   ```
   gh pr merge <number> --rebase --delete-branch
   git checkout main && git pull --ff-only origin main
   ```
   `--rebase` keeps `main`'s history linear, as it has always been.
   Merging pushes to `main`, and that is what makes Railway deploy.

6. **Run deploy validation + monitor + prod smoke** before declaring done,
   from the updated `main` — the script expects `git rev-parse HEAD`, and a
   rebase merge gives the commits new SHAs, so run from the old branch it
   waits for a SHA that never deploys:
   ```
   python scripts/validate_deploy.py --monitor-minutes 5
   npm run test:e2e:prod
   ```
   - `--monitor-minutes 5`: after the initial GREEN, wait 5 min and
     re-scan logs for ERRORs that surfaced under real traffic. PR37
     added this — declaring done at "initial GREEN + 6 generic smoke"
     was missing background-job + cron-fire regressions.
   - `npm run test:e2e:prod`: 22 prod Playwright tests covering every
     shipped page + key feature surface (filters, /projects bulk-edit,
     /calendar cells, Excel template downloads, recurring end_date
     input, admin-endpoint guards, etc.). PR37 grew this from 6 to 22.
   - For doc-only or trivial changes, --monitor-minutes 0 (the default)
     is fine.
   - #508: a push Railway doesn't build (only tests / docs / BACKLOG.md
     changed — its Watch Paths) reports `DEPLOY SKIPPED — nothing to
     deploy; live <sha> is healthy` after ~2 min, exit 0. Phase 8 is
     `[⏭️] N/A — Railway skipped`. Before #508 that printed "unreachable
     … DEPLOY RED" after 10 min; it was never an outage. Change Watch
     Paths in the dashboard → update `WATCH_EXCLUDES` in the script AND
     ARCHITECTURE.md's table (a test holds the two equal).
   - PR41: validate_deploy.py auto-emits the SOP Compliance Report
     template at the end of every GREEN run with Phase 8 pre-filled.
     Phase 1-7 are `[__]` placeholders the operator MUST fill in
     before declaring done — printing it makes silent skips impossible.
   - **PR48 watcher rule (2026-04-27):** when running validate_deploy
     in a background watcher pattern, do NOT pipe its output through
     `tail -N` — that swallows the auto-SOP template (~50 lines) which
     prints AFTER the deploy report. Use `tee` to a file or just keep
     the full output. The whole point of the auto-template (PR41) is
     defeated if the watcher truncates it before the operator sees it.
     Canonical pattern:
       ```
       until curl -s <healthz-url> | grep -q "<sha>"; do sleep 30; done
       python scripts/validate_deploy.py --monitor-minutes 5  # NO | tail
       npm run test:e2e:prod 2>&1 | tail -5
       ```
     Truncating prod-smoke output is fine (it's just N PASS lines);
     truncating validate_deploy output is not.

7. **Clean up:** `--delete-branch` already removed the branch on GitHub
   and locally; drop the stale remote-tracking ref:
   ```
   git fetch --prune origin
   ```

**No exceptions for people.** Typo fixes, doc-only edits and the
BACKLOG "mark SHIPPED" follow-up each get their own small branch and PR —
there is no "just push it to `main`" path any more, even with approval.
The only commits that land on `main` without a PR are the recurring audit
workflows' `chore(autofile): … [skip ci]` rows, pushed by the
github-actions bot (see "CI auto-files to BACKLOG.md" above). Turning on
GitHub branch protection for `main` would have to exempt that bot.

---

## Quality Gates (mandatory on every commit — NO EXCEPTIONS)

These gates run on EVERY change, no matter how small. Do not skip steps.
Do not run partial test suites. Do not deviate unless the user explicitly
says otherwise.

### CRITICAL: Phase 6 UI regression is NOT optional for UI changes

Any change that touches:
- a template file (`templates/*.html`)
- a static asset (`static/*.css`, `static/*.js`)
- a new route that renders HTML
- any CSS selector, layout change, or new UI element

REQUIRES a live-browser regression at BOTH desktop (1280×800) and
mobile (375×812). Passing Playwright tests that don't specifically
exercise the changed page/element DO NOT substitute for Phase 6.
Backend tests DO NOT substitute for Phase 6. HTTP 200 on `curl` DO
NOT substitute for Phase 6.

**Tool preference (2026-05-28):** Prefer `chrome-devtools-mcp` over
Claude Preview when both are available. They overlap on the basics
(navigate / click / fill / snapshot / console logs / eval) but
`chrome-devtools-mcp` adds: `list_network_requests` (verify the
right API endpoints fire on each surface), per-call response body
inspection, `lighthouse_audit` (a11y + perf scores), and
`performance_start_trace`. Use Claude Preview only as a fallback if
`chrome-devtools-mcp` isn't loaded. Both still need the same dev
bypass setup (seed + `.env.dev-bypass` + `preview_start
taskmanager-dev-bypass` to boot the Flask process).

**Anti-pattern that happened on 2026-04-18 (voice memo feature):**
The feature passed 16 backend tests, the full Jest suite, 23 local
Playwright tests, prod validation, and 5 prod Playwright tests. The
BACKLOG got marked ✅. Claude Preview was never opened on the new
page. A subsequent manual Preview pass found TWO real bugs:
  1. `.icon-btn` display mismatch between `<a>` and `<button>` — caused
     the new voice-memo button to render ~3px off compared to other
     icon-btns
  2. Capture bar overflowed on mobile (375px) because the added 4th
     icon-btn pushed it past the bar width — `<input>`'s intrinsic
     min-width from placeholder text prevented it from shrinking
Both bugs were invisible to every automated test in the suite. Both
would have been caught in 5 minutes of Preview at desktop+mobile.

**If the regression is skipped, the change is not complete.** Mark
BACKLOG status `🔄 IN PROGRESS — Phase 6 not yet run` rather than ✅
until a human-viewable regression is documented in the Regression Test
Report.

1. **ruff** — `ruff check .` — zero warnings
2. **pytest** — `pytest --cov` — FULL test suite, 80% coverage floor.
   Never run only the affected test file. Always run all tests.
3. **jest** — `npm test` — FULL JS test suite, all tests must pass.
   Node.js is required on all dev machines. If `node` is not found,
   STOP and install it before proceeding — do NOT skip unless the user
   explicitly approves it.
4. **Test report** — before committing, print a summary to the user:
   - Ruff status (pass/fail, warning count)
   - Python tests run, passed, failed + coverage percentage
   - Jest tests run, passed, failed
   - Any skipped or errored tests
   - Files changed in this commit
   Example:
   ```
   Quality Gate Report
   ─────────────────────
   Ruff:      PASS (0 warnings)
   Python:    247 passed, 0 failed
   Coverage:  93.7% (floor: 80%)
   Jest:      34 passed, 0 failed
   Files:     app.js, capture.js, style.css
   Status:    READY TO COMMIT
   ```
4. Only after the report shows all green: commit and push
- **Post-merge deploy validation** (after every PR merged to `main`):

  **Skip for doc-only changes.** If the push only touches `.md` files,
  `.gitignore`, or other non-code files that don't affect the running
  app, deploy validation is not required. Mark Phase 8 as
  `[⏭️] N/A — doc-only change` in the SOP Compliance Report.

  Railway does **rolling deploys** — the old container keeps serving
  traffic until the new container is healthy. A plain `curl /healthz`
  will happily return 200 OK from the OLD container while the new build
  is still running. Version-pinned validation is mandatory for code changes.

  **Preferred method — run the validation script:**
  ```
  python scripts/validate_deploy.py
  ```
  It auto-detects the expected SHA from `git rev-parse HEAD`, polls
  `/healthz` every 15s for up to 10 minutes, and prints the Deploy
  Validation Report. Exit code 0 = GREEN, 1 = RED, 2 = cookie expired.

  When `~/.taskmanager-session-cookie` is present (the mint-validator
  token), the script auto-enables TWO additional checks:

  - **Auth preflight**: hits `/api/auth/status` to confirm the validator
    cookie still authenticates. 401 means rotate the cookie before
    continuing any API calls.
  - **Error log scan**: queries `/api/debug/logs?level=ERROR&since_minutes=N`
    where N is the time since the new container's `started_at`. Any
    server-side ERROR row = DEPLOY RED. This is what catches 500s on
    routes that Playwright smoke doesn't exercise — the gap that let
    the 2026-04-19 enum outage slip past validate_deploy into "green".
    Client-side errors (`source=client`) are ignored by default to
    avoid browser-extension noise.

  To force-skip the log scan, pass `--no-check-logs`. To skip everything
  except `/healthz` SHA + checks, delete/rename the cookie file.

  **Manual method** (if the script is unavailable):

  1. Capture the expected commit SHA BEFORE validating:
     `EXPECTED_SHA=$(git rev-parse HEAD)`
  2. Poll `/healthz` every 15s, up to 10 minutes:
     ```
     curl -s https://web-production-3e3ae.up.railway.app/healthz
     ```
  3. The deploy is complete ONLY when ALL of these are true:
     - HTTP status is `200`
     - `status` is `"ok"`
     - `git_sha` equals `$EXPECTED_SHA` (this is the critical check —
       proves you are hitting the NEW container, not the old one)
     - Every check in `checks` is `"ok"`, `"skipped: ..."`, or `"warn: ..."`
     - NO check starts with `"fail:"`
  4. If `git_sha` still shows the previous SHA after 5 minutes, Railway
     is still building or the new container failed its own health check.
     Check the Railway deploy logs before continuing.
  5. If the `git_sha` matches but any check is `"fail:"`, STOP and
     investigate. Common failures and what they mean:
     - `database: fail` — DB connection broken (check DATABASE_URL)
     - `migrations: fail: at X expected Y` — alembic never ran; check the
       Railway dashboard `web` service's Custom Start Command still begins
       with `flask db upgrade` (#388 — there is no railway.toml any more;
       see ARCHITECTURE.md "Deploy configuration")
     - `migrations: fail: alembic_version table missing` — fresh DB that
       never had a migration; run `flask db upgrade` manually
     - `tables: fail: missing ...` — schema drift or wrong database
     - `writable_db: fail` — DB is in read-only mode or hot standby
     - `encryption: fail` — ENCRYPTION_KEY rotated or corrupted
     - `digest: fail: daily_digest job missing` — scheduler didn't start
     - `static_assets: fail` — build dropped a required file
  6. Never consider a deploy "green" based on HTTP 200 alone. The
     `git_sha` equality check is non-negotiable.
  7. **Print a Deploy Validation Report** to the user after every
     post-push check. Use this exact format so it's scannable at a
     glance:
     ```
     Deploy Validation Report
     ─────────────────────────
     Expected SHA:   <first 8 chars of git rev-parse HEAD>
     Deployed SHA:   <first 8 chars of healthz git_sha>
     SHA match:      PASS | FAIL
     HTTP status:    200 | 503
     Overall status: ok | fail
     Started at:     <started_at timestamp>
     Auth preflight: PASS | FAIL | (omitted if no cookie)
     Error log scan: PASS | FAIL (N server ERROR rows) | SKIP: <reason>

     Checks:
       database       ok
       env_vars       ok
       migrations     ok
       tables         ok
       writable_db    ok
       encryption     ok
       digest         ok | warn: ... | skipped: ...
       static_assets  ok

     Status: DEPLOY GREEN | DEPLOY RED
     ```
     Each check shows its exact status string. Warnings are allowed.
     Any `fail:` status, SHA mismatch, non-200 HTTP, failed auth
     preflight, OR any server-side ERROR rows in the log scan means
     DEPLOY RED
     and you must stop and investigate.
- **Post-deploy smoke tests** (after health check passes):
  1. Use Claude Preview (headless browser) to verify affected pages render
     without errors — check for console errors, broken layouts, missing elements
  2. For API-only changes, hit the affected endpoints with curl to verify
  3. For any UI/frontend change, also run the **mobile viewport check** below

- **Visual + functional regression** (mandatory for any UI/frontend change):

  Before committing UI changes, run a deep regression at both desktop
  (1280×800) and mobile (375×812). This covers layout AND functionality.

  **Setup:**
  1. Seed the local dev DB with realistic data (idempotent, safe to re-run):
     ```
     /usr/local/bin/python3.14 scripts/seed_dev_data.py
     ```
     Since #491 the seed carries the rough shapes real use has — a
     ~300-character title (Today), a bare-URL title (This Week) and an open
     task on an archived project (Backlog). Look at those rows on the pages
     you changed. Add `--many-backlog` (210 more Backlog tasks) when the
     change touches a long list; re-run without it before the gates.
  2. Start the local bypass server:
     ```
     preview_start taskmanager-dev-bypass
     ```
  3. Always navigate with `?nosw=1` to prevent service worker reload loops
     in the headless browser (e.g. `http://localhost:5111/?nosw=1`)

  **Phase 6 limitation — `?nosw=1` masks SW + CSP differences from prod
  (Bug #55, 2026-04-25):** the dev bypass disables both the service
  worker (via `?nosw=1`) AND Talisman/CSP enforcement (via the
  `if not TESTING and FLASK_ENV != development` gate in app.py). Pages
  that rely on external scripts (Mermaid CDN on `/architecture`,
  future CDN-loaded libs) need an additional check against prod after
  ship. Two options:
  - **Preferred**: ensure the prod-side smoke test asserts the rendered
    output (e.g. `expect(page.locator('pre.mermaid svg').first()).toBeVisible()`).
    See `tests/e2e-prod/smoke.spec.js` "architecture page renders Mermaid
    diagrams" for the pattern. This catches the regression at
    deploy-validate time, not user-report time.
  - **Manual fallback**: after deploy validation passes, do one more
    real-browser load of the affected page WITHOUT `?nosw=1` and
    confirm the page works through the SW path. Document in the SOP
    Compliance Report.

  This gap is the same class as #53's SQLite-vs-Postgres limitation —
  test environment ≠ prod environment. Mitigations are mechanical
  assertions in prod smoke (preferred) or explicit SOP human-process
  rules (fallback when mechanical isn't feasible).

  **Visual checks** (both viewports — desktop first, then mobile):
  3. Navigate to every page affected by the change
  4. For each page, check:
     - `preview_console_logs` — no errors
     - `preview_snapshot` — elements visible, not overlapping, text not
       truncated, buttons/inputs are tappable size (min 44×44px on mobile)
  5. Take a `preview_screenshot` of each affected page as proof

  **Functional checks** (both viewports):
  6. **Tasks page**: create a task via capture bar, verify it appears in the
     correct tier. Open detail panel, change fields, save, verify changes
     persist on reload. Click Done/Week/Backlog tier buttons, verify task
     moves. Test repeat dropdown (select Weekly, verify day picker appears).
     On /projects, drag a task line from one project card to another and
     verify the reassignment persists; confirm a cross-type drop is
     refused with a visible message (#344).
     Archive a project that has an active repeating task: the confirm
     must NAME the template, and after accepting, the template is
     inactive; Unarchive must ask nothing and bring it back (#353).
     Archive a project with NO templates and verify there is no dialog
     at all — the quiet case is the easy one to regress into a nag.
     #372: click a card task line — the task panel opens and the project
     panel does NOT. Open a project, click a task in its panel list —
     the task panel stacks on top, a save refreshes that list without a
     reload, and closing returns to the project panel. On mobile a tap
     opens the panel and a long-press still drags instead.
     #377: focus a card line, press Enter — focus lands on the panel's ✕;
     press Enter again — focus is back on that line. After a save, focus
     lands on the re-rendered line (card and side list alike).
     #386: ➕ New Task with a due date next week → it lands in Next Week,
     not Inbox; the same with NO date still lands in Inbox (the quiet
     case — easy to regress). On /calendar, click an empty future cell —
     the panel's Section already matches that date, and Save files it
     there. A dated task moved to Inbox via the bulk toolbar STAYS in
     Inbox (a deliberate placement is respected).
     #375: a project card's label reads "N active · M done" with two
     DIFFERENT real numbers for a project that has completed tasks (it
     used to repeat one number). Open it: "Completed (M)" is collapsed and
     nothing loads until you open it; then its done tasks list newest
     first and one opens the task panel. A project with nothing completed
     shows no Completed section at all.
     #365: with the bulk toolbar showing (/projects Select, or a ticked
     card on /tier/<name> and /completed), scroll to the very bottom — the
     last card sits fully ABOVE the toolbar and a click on it selects it.
     Hide the toolbar and the extra room under the page goes away.
     #381: open a task (board, a tier page, /completed, /calendar) and
     press Escape — it closes, exactly like ✕. Shift+Tab from ✕ lands on
     the panel's last control and Tab from there comes back to ✕; focus
     never reaches the page behind. On /projects, open a project, then a
     task from its list: the first Escape closes only the task (focus back
     on its line), the second closes the project. On /recurring, + New
     template then Escape closes the editor. Click ✕ and the backdrop
     too — the mouse paths must be unchanged.
     #406: the five pop-up dialogs — /recycle-bin Empty Bin confirm,
     /reflection Next Week's Focus, the board's ✨ Plan and 💡
     Auto-categorize reviews, a voice memo's Make recurring — and #417's
     Strength Forge how-to (ℹ️), log form and print sheet. Each closes on
     Escape WITHOUT running its action (nothing purged, set or applied),
     and Tab / Shift+Tab never leave it.
     #418: on the board, ✨ Plan one slot, close it while it still says it's
     thinking, then ✨ Plan another — only the second slot's name and rows
     show, however long the first takes to answer.
     #422: in a ✨ Plan with a new-task suggestion, make one other change
     fail (stub its PATCH to 500) and Apply — the new task's row leaves the
     list, the failed row is shaded and still ticked, a row you unticked
     stays unticked, and Apply remaining sends only the failed change.
     #424: with the browser in America/New_York and the clock at
     2026-10-28, the day strip runs Oct 26 to Nov 8 with no date twice and
     Next Week reads "Nov 2 — Nov 8"; at 2026-11-01 Tomorrow reads
     "Mon, Nov 2" and a due date of Nov 2 in the panel snaps Section to
     Tomorrow (Playwright `timezoneId` + `page.clock.setFixedTime`).
     #425: on /voice-memo (fake mic, parse stubbed, Add All real), route
     one row to GOAL with a category, one to PROJECT, Make another recurring
     (Weekly with no day is refused in the pop-up) — Add All creates a goal
     in that category, a project and a template, and says "Added 1 task,
     1 goal, 1 project and 1 recurring task."
     #426: open a task a weekly template spawned, push its due date to the
     Tuesday after next and Save — the template's start date doesn't move
     and next Monday's preview is still there; push it past the template's
     Stop-after date and Save still succeeds.
     #427: open a task whose goal you set by hand (its project has a
     different goal), pick Project "(no project)" — the Goal stays, and
     Save keeps it; the same on a task whose goal came from its project
     blanks the Goal. In 💡 Auto-categorize, a task captured with a
     project shows that project and its goal; flip the row's Type and a
     goal set by hand is still selected while the project of the other
     type drops (#475); Apply leaves the task on that goal, no project.
     #429: double-click Save on a NEW recurring template, a new goal, a new
     project and ➕ New Task (or press Enter twice), double-tap Add All on a
     voice memo / scan, and a /review button: exactly one of each is made and
     /review shows the next task, not the one after. In the capture bar,
     press Enter twice then type — one task, and what you typed stays.
     #430: make the server refuse a write (stub its PATCH/DELETE to 500) and
     use a quick tier button, a drag to another tier, the panel's Delete and
     Inbox triage (one of two refused): each says "… didn't save: <reason>.
     The page now shows what's saved." and the card is where the server has
     it (Delete keeps the panel open; triage moves the other one).
     #431: on /reflection, type, wait for "Draft saved", make "Analyze so
     far" fail (stub /api/reflection/draft/analyze to 500): you stay on the
     writing view with the text, the reason shows under the buttons, and
     after a reload the draft still holds the text.
     #433: give a task two subtasks. Select it plus another card, Status ▾ →
     Mark complete: the question says "1 of them has 2 open subtasks, which
     will be completed too" and all four end up completed. Delete a parent
     from its panel: the question names its subtasks, they leave the board,
     the Recycle Bin shows ONE row "+2 subtasks come back with it", and
     Restore brings all three back. Deleting a task with no subtasks asks
     nothing (the quiet case). On /goals, ticking a parent asks first; No
     leaves it unticked and open.
     #434: archive a work project that still has an open task, then on the
     board (and /tier/<name>) click Work: the task shows under
     "<name> (archived)" in a quieter header, and the section count equals
     the cards shown.
     #435: tick a Today card, Section ▾ Tomorrow, Apply: the card shows ONLY in
     Tomorrow (not in Today too) and reads tomorrow's date.
     #436: on /plan (stub /api/planner/weekly), a MOVE row with no date on a
     task dated weeks out, to Backlog: Accept (and, on another, Apply all
     remaining) moves it and the date stays (into This Week it now drops,
     #466); the button reads "Apply all remaining".
     #437: on /reflection (stub the analysis POST to a real reflection id),
     propose a create plus an update of a task id that doesn't exist, Apply:
     the review stays, the create row reads "✓ applied" and is greyed, the
     update row stays ticked with "Couldn't update task … no longer exists",
     Apply again creates nothing twice, and History reads "◐ partly applied".
     #438: Help → Sections shows "Nightly re-sort and the new week" at both
     widths (the rules themselves are cron behavior, covered by pytest).
     #439: Help → Email digest lists the up-to-3-hours catch-up line at both
     widths (the scheduler lock and catch-up are covered by pytest).
     #440: make each page's first load fail (override fetch for its URL —
     /api/tasks, /api/goals?is_active=all, /api/projects?is_active=all,
     /api/recurring?all=1, /api/recycle-bin, /api/settings/*, /api/weekly-focus):
     each says "Couldn't load … Retry" where its content goes, no "All caught
     up" / "0" / "Loading…" forever, the Focus panel has no slots to type
     into, New Goal / New Project panels open AND close, a failed calendar
     refresh keeps what was drawn, and Retry (once the server answers) draws
     the real page. The quiet case: a normal load shows no message anywhere.
     #441: slow the server's answers (fetch override with a delay). In the
     Focus panel edit slot 1, click into slot 2 and keep typing while slot 1
     saves — slot 2 keeps its text and focus. Edit a slot and click Next Week
     at once — Next Week stays showing and the edit lands in This Week.
     Open a task with subtasks, close it, open another before its list
     answers — no foreign subtasks. On /goals tick a linked task, close,
     open another goal before it answers — that goal's own list stays.
     Click a recurring preview card, open another task before it answers —
     the other task stays open, no alert. The quiet cases: a plain save,
     a plain preview click, a plain tick all still work.
     #467: on /calendar, a Today task dated before this Monday shows on
     TODAY's cell with a rust left stripe (hover: "overdue, was due …"); a
     Backlog task dated before this Monday is under Backlog & Freezer in
     Unscheduled with the stripe; a task due today has no stripe.
     #468: on the board with no filter on there is NO empty copper bar above
     Focus; type in Search and the "Filters are on" banner appears, clear it
     and it goes.
     #442: on /voice-memo make the upload fail (fetch override, fake mic):
     the error says the recording is kept and Upload again resends the SAME
     audio; Try Again still records anew. Make Add All fail: you stay on the
     review with every row and edit, the message says to check the Inbox,
     and Add All again works. On /strength-forge make writes fail: quick log,
     ✕ Undo, flare start and the log form's Save each say "… didn't save";
     the log form stays open with the entries.
     #443: on /tier/tomorrow (and another section page) type in the capture
     bar ("Add a task to Tomorrow…") and press Enter — the task lands in
     THAT section; "#backlog" there still files to Backlog; the board's bar
     with no tag still files to Inbox (the quiet case).
     #444: the nav Inbox badge on /settings, /calendar, /reflection,
     /strength-forge … equals the Inbox count (it said "0"). Bulk Mark
     complete on the board: the Completed count and the Today ring change
     without a reload; panel Delete of a completed task drops it from
     Completed. /settings Import History → Undo: Active Tasks and the badge
     drop at once. Pause a template, refresh (or wait for the poll): its
     board previews go. A completed card's date is the LOCAL day.
     #445: on /calendar at 2 weeks, a task dated in week 3 is in the side
     panel's "Later · after <last day>" group, its date first, and on no
     cell; click opens it; switch to 4 weeks and it is on its day and gone
     from Later. With nothing past the grid there is NO Later group (the
     quiet case). /settings Preview Digest with an overdue Today task: it is
     listed ONCE, under Today, with a red "overdue" pill.
     #446: with focus off any field, `window.__userIsBusy()` is false on an
     idle page (every page — the quiet case: true would strand the user on
     old code), and true while the goal panel, project panel, /recurring
     editor, ✨ Plan review, 💡 Auto-categorize review, Recycle Bin confirm
     or a Strength Forge pop-up is open; false again once it closes.
     #447: the task panel title, goal title + quarter, recurring title + URL
     and project name + quarter stop accepting typing at their limit
     (500 / 20 / 500 / 2000 / 200 / 20). A capture of 600+ characters says
     "Capture failed: Title is too long: N characters, the limit is 500." and
     the text stays in the bar. An import with one 700-character line saves
     every row, that one cut to 500 ending in "…". A normal save still works.
     #448/#472: Help → Recurring (preview click), Filters (four, chips),
     Plan my week, Auto-categorize, Calendar, Recycle bin, Print view, Email
     digest (HTML + text, real order) and Settings read as corrected, at both
     widths with no sideways scroll.
     #474: delete a task, then (in another tab still showing it) press its
     Done: "… didn't save: This task is in the Recycle Bin — restore it there
     first." and the card goes; it is still in the bin. Restore still works.
     #475: open a work task on a work project whose goal came from the
     project, change Type to Personal — Project shows "— None —" and Goal
     clears; with a goal set by hand, Goal stays; Save keeps exactly that.
     Capture "x @<name>" where <name> only matches a project of the other
     type — the notice names that project and the task has none. /goals
     Add linked task on an archived goal and the /recurring editor with a
     project of the other type each say why and change nothing. A task
     already on an archived project still saves unchanged (the quiet case).
     #477: on /utilities, Run the tech-debt audit (stub its run + status
     answers — a real run auto-files rows into your local BACKLOG.md): the
     button counts "Running… (Ns)", then the per-check result shows; make
     any Run answer 429 — the card reads "Failed: Too many runs — wait a
     minute and try again." (the limit itself is covered by pytest).
     #449: at 375 the capture box has the first row to itself (the full bar
     width) on the board, /tier/<name> and /goals, the type select and icon
     buttons on the row below; at desktop it is one row as before.
     #450: at 375 every typing field (capture box + type select, search,
     Focus slot selects, panel fields, review rows) computes to 16px, so iOS
     doesn't zoom on tap; no page scrolls sideways; desktop sizes unchanged.
     #451: tick a board card — it turns copper-tinted dark, text readable;
     the task panel's ✓ Complete is sage with dark text; /review Keep and
     Snooze have dark text; preview cards read muted cream and stay dark on
     hover (tints: dark_contrast.spec.js measures them).
     #452: at 375 on a touch device, open the board's Completed section and
     a card's Re-open ▾ — all seven sections show over the cards below and
     the page doesn't widen; swipe a card left — Move and Delete slide in
     inside it (also on a ~820px touch screen). /utilities and /strength-
     forge show no box that should be hidden; at 1280 the bulk toolbar is
     one row; /settings import history scrolls sideways at 375.
     #486: at 375 scroll the board (and /settings): the app name and capture
     box scroll away and only the tab strip (~59px) stays at the top; at the
     top of the page the capture box is there to type into. On /reflection
     tick two rows and scroll — "Analyze together" sticks just below the
     tabs (at 1280 too), not behind them. A /docs TOC jump lands its heading
     below the tabs. At 1280 the whole nav stays pinned (the quiet case).
     #487: on /projects press Select — each card's checkbox sits on its own
     card and ticks it. Open Type ▾, Status ▾, Priority ▾ and Goal ▾ at both
     widths: each menu is wholly on screen (Goal ▾ opens upward and scrolls)
     and its last option can be picked. /scan with the upload stubbed, as
     Goals and as Projects, and /import Paste Project Names with a name that
     already exists: at 375 nothing scrolls sideways, the title has its own
     line, and the menus / quarter / "duplicate" badge wrap below it.
     #453: at 375 every button, link, select and date/search box is at
     least 44px tall (the board's search, Focus tabs, section headings,
     bulk toolbar + its menus, calendar task lines, /plan's date, Strength
     Forge ✕ / ℹ️, /utilities "View latest runs", /print) and every
     checkbox/radio at least 24px (subtask, checklist, goal linked task,
     /recurring, /projects Select, Inbox triage, /scan, /reflection);
     tests/e2e/mobile_tap_targets.spec.js measures them. At 1280 nothing
     changes size (the quiet case).
     #454: on /goals, /projects, /recurring and /calendar, Tab to a goal or
     project card, a template row, or a calendar task and press Enter (Space
     on a card too) — its panel opens with focus on ✕; Escape closes it and
     focus is back on that card / row / line, also after Save on a goal. On
     /calendar each day's "+" (Tab to it, Enter) opens a new task dated that
     day; the date in the header wraps, never cut short. A click opens
     everything exactly as before (the quiet case).
     #455: on /import open each file flow (Excel tasks / projects / goals,
     .docx, transcript file) and /scan: Tab lands on the file picker, its
     "Choose …" box shows the copper ring, and Enter opens the picker. A
     click on the box opens ONE picker (it used to ask twice).
     #456: open a project (and a goal) with a completed task, Tab to
     "Completed (N)" and press Tab — focus moves on (to its rows when open,
     else to Save), never back to ✕.
     #457: tick a card, Tab to Status ▾ and press Enter — the first item has
     focus, ↓ / ↑ move (wrapping), Escape closes it with focus back on
     Status ▾. The same for Inbox triage, a completed card's Re-open, Due
     date ▾ → Pick a date… (Enter applies, Escape closes), /projects Type ▾
     and /recurring Frequency ▾ (which opens on screen). A mouse click on an
     item, and a click outside, work as before.
     #458: the first Tab on a page shows "Skip to main content"; Enter lands
     the page's content BELOW the pinned nav. Tab from a board card's ✓ onto
     its quick buttons — they show (at 375; since #462 desktop has Move ▾). In a task panel type 2+
     letters under Parent task, ↓ highlights a match, Enter picks it WITHOUT
     saving; Escape closes the list only, a second Escape the panel; a click
     still picks. Stage a bulk change — the chip looks the same, Enter on it
     (or a click) drops it. a11y_gaps.spec.js checks every control on 19
     pages has a name and every panel/dialog says role=dialog aria-modal.
     #421: on the board, 💡 Auto-categorize with its answer slowed (fetch
     override), close it while it's thinking — it stays closed and empty when
     the answer lands; open it again and only the new run's rows show. Apply
     all with a PATCH held, close, reopen: the new run stays open with its own
     "Apply all (N)". A plain run still applies and closes (the quiet case).
     #423: 💡 Auto-categorize two Inbox tasks with one PATCH stubbed to 500,
     Apply all — the dialog stays on the failed row ("Apply remaining (1
     failed)") and the saved task has already left the Inbox column behind it.
     #460: make a "Specific weekdays" (Mon/Wed/Fri) and a "Monthly (nth
     weekday)" (2nd Tue) repeating task: the board badges read "↻ Specific
     weekdays" / "↻ Monthly", their previews "🔁 Specific weekdays · …", and
     /recurring reads "Weekly on Mon, Wed, Fri" / "Monthly on the 2nd Tue" —
     no raw value (multi_day_of_week, a weekday number) anywhere.
     #461: on /projects drag a task whose goal came from its project onto a
     project with NO goal — its goal clears; a task whose goal you set by
     hand keeps it (the panel's Project select already did this). Give a
     parent with a subtask a project that has a goal — the subtask follows
     to the new project AND goal.
     #462: at 1280 click the centre of a long board card title (Backlog /
     Freezer columns) — the task opens and doesn't move; no button sits on
     the title or badge line. Move ▾ (left of ✓) lists the other sections
     (not Inbox) + "+ Subtask" (not on a subtask); Freezer moves the card;
     Enter / ↓ / Escape / Tab work from the keyboard. On a ~820px touch
     screen Move ▾ shows and its items are 44px. At 375 the row under the
     title is unchanged and there is no Move ▾ (the quiet case).
     #463: complete a subtask, delete its parent, open the subtask on
     /completed and click its "deleted" Parent task link — the panel says
     "This task is in the Recycle Bin." and shows Save + ↩ Restore only (no
     Complete / Copy / Cancel / Delete); Restore brings it back and closes
     the panel; a refused Restore (stub PATCH 500) says so and stays open.
     The next task opened has its four buttons back (the quiet case).
     #464: on /reflection type, then Finish & analyze with its POST made to
     fail BEFORE saving (fetch override: 429 with an HTML body, or a dropped
     connection) — you stay on the writing view with the text, the reason
     shows under the buttons ("…Nothing went to your history…"), and the
     draft keeps saving (reload: the text is back). A 422 with
     {saved: true} still shows the error screen with the history line.
     #465: import a task (/import or the API), give it a subtask, then
     Settings → Import History → Undo — the subtask leaves the board with its
     parent and is NOT listed on its own under the bin's Deleted tasks;
     Recycle Bin → Restore on that batch brings both back. A subtask you
     completed before the undo stays completed (the quiet case).
     #466: on the board, Move ▾ (the row at 375) a due-today task to Backlog —
     its date is gone and it's off today's /calendar square; a Backlog task
     dated ~6 weeks out moved to This Week loses that date and is still in
     This Week after the 00:03 re-sort (pytest runs the re-sort); a task
     dated ~6 weeks out moved to Backlog KEEPS its date (the quiet case).
     Changing Section in the task panel keeps the date shown there.
     #470: on /voice-memo (fake mic, upload stubbed) make the first Add All
     answer 500 — "Nothing was added, and your list is still here — Add All
     again.", every row and edit stays; Add All again (real) adds each item
     ONCE (check the Inbox: no doubles). A plain Add All still says what it
     made (the quiet case). The all-or-nothing rule itself is pytest's.
     #471: on /scan make the upload fail (fetch override) — the error box is a
     dark rust box with cream text, not light pink. On /goals the progress
     tracks are dark with the copper fill standing out. A task panel's Parent
     task pill for a completed / cancelled / deleted parent is a dark tint
     (sage / amber / rust), and a field's 🎤 while listening turns red like
     the capture bar's (dark_contrast.spec.js measures all four).
     #473: with the answer slowed (fetch override), `window.__userIsBusy()`
     is true while /scan reads the image, /import parses, /plan plans and
     /reflection analyzes, and on each review (and /import's summary). It
     goes false again once the scan / import is added, every /plan row is
     accepted or ignored, the reflection is applied, or Start Over / Rescan /
     Cancel is pressed (the quiet case — true would strand you on old code).
     #478: import two projects (Import → Paste Project Names), Undo it in
     Settings → Import History: /recycle-bin reads "2 projects across 1
     batch." with Empty Bin ON, the row reads "2 projects", Restore asks
     "Restore 2 projects from this batch?" and brings them back, Purge names
     them too; Settings "Recycle Bin (N)" counts them. An empty bin still
     reads "No undone imports." with Empty Bin off (the quiet case).
     #479: with a past-dated task in This Week, one in Today and one in
     Backlog (insert them in the dev DB — the API re-files a past date),
     /print lists the This Week one ONCE, under This Week, in red reading
     "overdue, was due …" with its checklist; the Today one likewise under
     Today; Overdue holds only the Backlog one. A task due today prints
     plain (the quiet case).
     #480: give an imported task a subtask that shares its batch (insert it
     in the dev DB), tick only the subtask on /tier/today and bulk Delete:
     it is listed under the Recycle Bin's Deleted tasks (it used to vanish).
     Deleting the parent still takes the subtask along (the quiet case).
     #481: on /import (Paste Tasks, parse stubbed) give a WORK row a
     PERSONAL project and Import Now (real): both rows import, and the done
     message ends "Added without a link: "<row>" — "<project>" is a personal
     project and this is a work task." A reflection apply whose summary has
     notes lists them on the done screen. A batch with fitting links reads
     exactly as before (the quiet case). Server rule: pytest.
     #482: give a Work project two tasks (one with a subtask) and a repeating
     task; open it, set Type to Personal, Save — the confirm reads "3 tasks
     and 1 repeating task on "<name>" become Personal too."; Cancel changes
     nothing; OK retypes them all. /projects Select → Type ▾ Work asks the
     same and retypes them back. A project with no tasks changes type with
     no confirm, and a Save that keeps the type asks nothing (quiet cases).
     #483: the /recurring editor's Project lists only the Type's projects
     and re-lists (dropping an unfit pick) when Type changes; /recurring
     Select → Project ▾, the board's Select → Project ▾ in the All view, an
     /import review row (follows its Type) and a /plan row (stub the planner
     with task_type) list only that type — a Work + Personal selection says
     "both Work and Personal — pick one type" (pickers_by_type.spec.js).
     #485: every copper button reads dark text — Save / + New Goal / the
     /import buttons, Freeze on /review, an active filter chip, the Inbox
     badge, today's day-strip cell, a bulk chip (and its hover stays
     copper, not blue); a red Delete keeps white text (the quiet case).
     copper_contrast.spec.js measures them and every copper fill on 19 pages.
     #488: on /scan (upload stubbed) scan as Goals — the review reads
     "Review Goal Candidates" and "Add All to Goals" / "Add Selected to
     Goals"; as Projects, "… to Projects"; Scan Another then Tasks reads
     "Add All to Inbox" again (the quiet case).
     #490: on /scan (upload stubbed, Add All real) a goal keeps its
     category, priority, quarter and actions, a project its name, type and
     quarter, a task its type (scan_confirm_roundtrip.spec.js reads each back).
     #489: bring up each review (stubbed: /import tasks / goals / projects,
     /scan × 3 kinds, /voice-memo, /plan, 💡 Auto-categorize, /reflection)
     — every control has a name, and a row's tick box reads "Include
     “<title>”"; edit a row's title and its names follow
     (review_rows_named.spec.js). The rows look exactly as before.
     #491: on the default seed, the bare-URL and ~300-character titles stay
     inside their cards on the board, /tier/<name>, /calendar and /print at
     both widths (board cards cut them to one line with "…"; /print wraps
     them) and no page scrolls sideways (rough_text.spec.js); Work view
     shows the open CoP task under "Community of Practice (archived)".
     #492: /architecture at 375 — each row of the four gate tables is a card
     (first cell as its heading, the rest labelled "WHAT IT ASSERTS",
     "SCHEDULE", …) and no cell runs off the screen
     (architecture_tables.spec.js); at 1280 they are the same tables as before.
     #493: open a completed task (/completed, click its title) — Subtasks
     reads "Re-open this task to add a subtask." with no + Add, and the card
     offers no + Subtask; an open task's panel still adds one (the quiet
     case); complete a task in another tab, then + Add in the stale panel —
     "That task is completed — re-open it first." and the text stays
     (subtask_parent_active.spec.js; the API rules are pytest's).
     #494: import a task, give it a subtask, Settings → Import History →
     Undo: the confirm says "1 subtask you added goes with it."; in the
     Recycle Bin the batch reads "1 task +1 subtask you added", Restore asks
     "… 1 subtask you added comes back with it." and Purge "… is deleted
     with it."; a batch with none reads exactly as before
     (bin_added_subtasks.spec.js).
     #495: on /reflection (History stubbed), open a partly applied row —
     📋 Review proposals shows the review with "Saved proposals — no new
     Claude call.", the landed row "✓ applied" and unticked, and Apply sends
     only the rest (no analyze call); a fully applied or proposal-less row
     has no such button (reflection_review_saved.spec.js).
     #496: on a /voice-memo review the GOAL route chip (sage) and PROJECT
     (amber, no longer pink) read dark text like TASK; /reflection's CREATE
     badge and a day-strip cell under a dragged card too; DELETE keeps white
     (sage_contrast.spec.js measures them and every sage fill on 19 pages).
     #364: on /reflection (History stubbed) a Delete project row whose project
     has running repeating tasks reads "This will pause 2 repeating tasks: …
     They resume when you unarchive the project."; a Delete goal row says
     "… the goal."; a delete with nothing to pause has no line (the quiet
     case) (reflection_archive_pause.spec.js; the map itself is pytest's).
     #361: archive a project and a goal that a Today task, a live project and
     a repeating task point at: the board card's badges read "<name>
     (archived)" (dashed, italic), the live project's /projects card reads
     "Goal: <title> (archived)", the /recurring row "proj: … (archived)";
     a live link reads plain (archived_link_labels.spec.js).
     #419: Tab to Strength Forge's ℹ️ and press Enter — focus is on the
     how-to's ✕; Escape puts it back on that ℹ️. Same for 💡 Auto-categorize
     (Enter, Escape → back on the button), the Recycle Bin Empty confirm (its
     DELETE box keeps focus; Escape → back on Empty Bin) and a voice memo's
     Make recurring. A tap / click open shows no focus ring (the quiet case)
     (modal_focus.spec.js; all eight dialogs: modal_focus.test.js).
     #295: Tab to a board card's title (the ring sits on the title) and press
     Enter — the task panel opens with focus on ✕; Escape and Save put focus
     back on that title; Space opens it too; Tab from the title reaches the
     card's ✓. Same on /completed. A click / tap still opens the card (the
     quiet case) (card_keyboard_open.spec.js).
     #293: on /calendar each Unscheduled section (Inbox, This Week · no day,
     Next Week · no day, Backlog & Freezer) has a + on its header: it opens a
     new task whose Section is that one (Backlog for Backlog & Freezer) with
     no date, and Save files it there undated. A day's + still dates the
     task (the quiet case) (calendar_group_add.spec.js).
     #285: on /utilities the project→goal card does NOT flag a personal
     project on a BAU goal, and still flags one on a work goal (the quiet
     case); a personal task's Goal picker lists BAU goals
     (bau_both_sides.spec.js; voice/scan keep personal + bau: pytest).
     #204: open https://shigsdev.github.io/taskmanager/ (after the status
     page deploys) at both widths — it reads "The app is up.", the deployed
     commit matches /healthz's git_sha, and no page scrolls sideways; served
     locally (python -m http.server in status/) it reads "Can't reach the
     app" (prod allows only the Pages origin). Help → If the app won't load.
     #371: on /calendar with /api/icloud/events stubbed (the dev server has
     no ICLOUD_*): events sit above each day's tasks with their time and the
     calendar's color stripe, a two-day all-day event shows on both days,
     click (or Enter) opens the read-only details (When / Where / Calendar)
     and Escape puts focus back on the line; a 502 says "Couldn't show
     iCloud events: …" above the grid and the tasks still draw; ↻ Refresh
     iCloud POSTs once. Unstubbed, there is no strip and no event (the quiet
     case) (calendar_icloud_events.spec.js).
     #498: on the board with /api/icloud/events stubbed, at 1280 today's
     day box reads "9:30am <title>" and "+2" and opens /calendar; at 375
     it is a dot, the whole box (>=44px) is the link and the strip keeps
     its height; unstubbed there is nothing (the quiet case)
     (day_strip_icloud.spec.js). /settings Preview Digest with iCloud set
     up leads with Today's calendar (the failure line is pytest's).
     #501: open a task with a weekly repeat — Repeat shows Start on (its
     template's date); set it two weeks out and Save: reopen shows it, the
     previews before it are gone, the task itself stays. Clear it and Save:
     it stays blank. Pick Weekly on a dated task with no repeat — Start on
     fills with the due date. On /recurring, + New template has a blank
     Start on; set one, Save, the row reads "(from …)"; a Start on after
     Stop after says "The start date must be on or before the Stop after
     date." (recurring_start_date.spec.js).
     #363: on /recurring, Pause a template — it STAYS on the list with a
     dashed border and PAUSED; open it and Resume brings it back. Delete
     one — it leaves the list (it must not come back as PAUSED). Archive
     a project with a repeating task: its row reads "PAUSED — project
     archived".
     #507: in the preview, open /login/google (it heads to Google — go back,
     don't sign in), then /login/google/authorized?code=x&state=other — you
     land on /login with "That sign-in didn't finish. Please sign in again."
     in a rust box, 16px off each edge at 375; reload and it's gone. A plain
     /login has no box (the quiet case) (test_oauth_state_mismatch_handler.py).
     #526: on /strength-forge open ✎ Log details — every resistance box
     (and one from + add set) has inputmode="decimal", so a phone shows the
     number pad; it is still a text box ("Medium" types and saves), and at
     1280 the Light / Medium / Heavy picks still show (the quiet case).
  7. **Goals page**: verify goal cards show progress bars with correct task
     counts. Filter by category/priority/status, verify results change.
     Expand a card's `Projects (N)` toggle, drag a project chip onto
     another goal card, verify the move persists on reload (#343).
     Drag one onto the `No goal` zone and verify it unassigns. Drop
     onto a COLLAPSED card and verify that works without expanding it
     — that is a recorded user decision, not an implementation detail.
     Then verify BOTH halves of the #351 flatten guard, because each
     half can break without the other: a project whose tasks sit on
     two or more goals must raise a confirm naming every goal it will
     overwrite, and a project whose tasks all share ONE goal must
     raise none at all. The second is the easy one to regress into a
     nag. Confirm a recurring template on the project moves too (#352).
     Then the #349 archive controls: the `Active only / Archived / All`
     filter actually changes what renders, the panel button reads
     Archive on a live goal and Unarchive on an archived one, and
     **Delete permanently is disabled with a readable reason** on both
     a live goal and an archived-but-referenced one. A disabled button
     whose hint is wrong or missing is the failure mode here — it was
     caught reading "1 task still point at this goal" by eye, not by a
     unit test.
     Then #368, the same pair as /projects': archive a goal that has an
     active repeating task — the confirm must NAME it, and after
     accepting the template is inactive; Unarchive must ask nothing and
     bring it back. Archive a goal with NO templates and verify there is
     no dialog at all.
     #372: open a goal and click a Linked Tasks row — the task panel
     stacks on top; a save refreshes the goal's list without a reload,
     and closing returns to the goal panel. Ticking a row's checkbox
     must still only complete it, never open the panel.
     #377: Enter on a focused linked row puts focus on the panel's ✕;
     closing returns it to that row, and after a save to the re-rendered
     row. A mouse or tap open shows no focus ring.
     #381: with a linked task open on top of the goal, Escape closes only
     the task (focus back on its row); a second Escape closes the goal.
     #375: under Linked Tasks, "Completed (N)" matches the card's "N of M
     tasks done"; opening it loads the done rows (checkbox ticked and
     disabled) newest first, and one opens the task panel.
  8. **Review page**: click Keep/Freeze/Snooze, verify the card advances
     and the progress counter updates.
  9. **Settings page**: verify stats reflect the seeded data counts.
     Then #369: Import History → Undo on an import whose project has an
     active repeating task — the confirm must NAME it; cancel and the
     button reads Undo again. Undo on an import with NO templates must
     show the plain confirm with no "pause" line.
     #499: Siri voice review → Make a new token: the token shows once in
     full (no cut-off at 375), Copy token and Copy header value put it /
     "Bearer <token>" on the clipboard, the list gains an Active row with
     its id; Revoke (and Revoke by id with a `jti=` line) marks it Revoked;
     a bad id says why; Done hides it. `__userIsBusy()` is true only while
     a new token shows. (A revoked token's 401 is pytest's — the dev bypass
     authenticates every request locally.)
     #500: the Siri voice review card's hint says the token can also
     rename / re-date and add a task; Help → Hands-free voice review reads
     "What you can say", Steps 1–5 with Part 2's `/answer` action and the
     "Add a task" Shortcut, at both widths with no sideways scroll. (What
     each spoken answer does is pytest's: test_voice_answer*.py.)
     #504: Help → Hands-free voice review shows numbered step cards 0–21
     with "When it's right" drawings; each of the three Copy buttons says
     "Copied" (or "Selected — tap Copy") and puts its address on the
     clipboard; at 375 the address boxes fit and the buttons are 44px. Help
     → Apple Health (not built yet) is in the contents and reads at both
     widths.
     #505: "Or have Claude build them on a Mac" shows the brief in a
     full-width box at both widths (16px at 375, no sideways scroll); its
     Copy button copies the whole brief.
     #523: Help → Hands-free voice review shows "Quickest on a Mac: one
     command builds both" with `python3 scripts/build_voice_shortcuts.py
     --open` at both widths, no sideways scroll (the files themselves are
     pytest's: test_build_voice_shortcuts.py).
     #522: Help → Connect Claude (claude.ai) is in the contents and reads
     at both widths with no sideways scroll; its "Turn it off" link and
     Rotate every secret step 19's link each land on their section below
     the pinned nav. (The /mcp protocol and scope are pytest's:
     test_mcp_api.py / test_mcp_tools.py; MCP Inspector before ship.)
     #530: Help → Connect Claude lists "List, add and edit goals" and
     "… projects", the held-back project edit and "archive a goal or
     project" under what it can't do, at both widths with no sideways
     scroll. (The tools and the apply_to_tasks rule are pytest's:
     test_mcp_goal_project_tools.py.)
  10. **Import page**: verify buttons render and are clickable.
      #390: in the task preview a row WITH a due date shows its Tier
      locked to the date's section with "Set by due date"; clearing the
      date unlocks it and restores the row's own tier; an undated row is
      never locked. Same on the **voice memo** review screen (stub the
      recorder + `/api/voice-memo` — see the #390 Playwright test) — and
      check the voice row stays inside the viewport at desktop width.
      #432: Paste tasks, Parse (stub its answer to arrive late), press Back
      and open Paste Project Names before it answers — you stay there, no
      review appears and nothing is imported. Parse, Start Over, come back:
      Parse is clickable again; a picked Excel file is forgotten.
  11. **Scan page**: verify radio buttons toggle and upload area is tappable.
  12. **Recycle bin**: verify batch entries show, Empty Bin button is visible.
      #428: delete a task from its panel, open the Recycle Bin — it is first
      under Deleted tasks, with its section; Restore turns the row into
      "Restored to <section>." and the task is back in that section. The
      Settings "Recycle Bin (N)" count includes deleted tasks.
      #373: import a project, give it a repeating task, Undo it in Settings
      → Import History: on /recycle-bin, Purge and Empty Bin each say "1
      repeating task on it (them) stays paused: "<title>". Resume it on
      Recurring …"; after the Purge it is PAUSED on /recurring. A batch
      with none reads exactly as before (bin_stays_paused.spec.js).
  13. **Print view**: verify tasks are listed with correct tier grouping.
  14. **Architecture page** (#405): at mobile every diagram draws full size
      (labels ~16px, not 2–8px) and swipes sideways inside its own box —
      the page itself never scrolls sideways. Tap a diagram's "⤢ Full
      screen" button: it opens full screen at natural size with focus on
      ✕; Escape closes it, and so does ✕, and the diagram is back in its
      box with focus on its button. At desktop there are NO Full-screen
      buttons and the diagrams look exactly as before.

  **Cleanup:**
  15. Stop the bypass server and delete `.env.dev-bypass` before committing.
      The canonical teardown is `python scripts/stop_dev_bypass.py`
      (cross-platform: Windows netstat + Unix lsof; finds any
      process on port 5111, kills it, removes the marker file).
      **Never leave `run_dev_bypass.py` running in a `Bash
      run_in_background=true` task** — orphans show up as stale
      "open tasks" the user has to manually kill (user-reported
      2026-05-11). Prefer letting `run_all_gates.sh` manage the
      bypass itself (it has a `trap`-EXIT cleanup); use
      `mcp__Claude_Preview__preview_start`/`preview_stop` for
      Phase 6 (lifecycle-managed); call `stop_dev_bypass.py`
      explicitly for any ad-hoc starts.

  **What automated testing CANNOT cover** (tell the user to manually verify):
  - OAuth-protected pages on Railway (bypass is local-only)
  - Native mobile features: touch gestures, PWA standalone mode, Web Speech
  - Real device quirks: iOS Safari address bar, Android keyboard overlap

  **Regression Test Report** (mandatory after every regression run):

  After completing the regression, print a **Regression Test Report** so
  the user can see exactly what was tested and at which viewport. Use this
  exact format:

  ```
  Regression Test Report
  ───────────────────────
  Seed data:          24 active, 5 completed, 3 recycled, 4 goals, 4 projects, 5 recurring
  Console errors:     0

  Desktop (1280×800)                          Mobile (375×812)
  ─────────────────────                       ─────────────────────
  Tasks: capture bar create     PASS          Tasks: capture bar create     PASS
  Tasks: detail panel save      PASS          Tasks: detail panel save      PASS
  Tasks: persist on reload      PASS          Tasks: persist on reload      PASS
  Tasks: project assign persists PASS         Tasks: project assign persists PASS
  Tasks: tier button move       PASS          Tasks: tier button move       PASS
  Tasks: repeat dropdown        PASS          Tasks: repeat dropdown        PASS
  Tasks: dated task skips Inbox PASS          Tasks: dated task skips Inbox PASS
  Tasks: undated stays in Inbox PASS          Tasks: undated stays in Inbox PASS
  Tasks: calendar cell section  PASS          Tasks: calendar cell section  PASS
  Tasks: moved-to-Inbox sticks  PASS          Tasks: moved-to-Inbox sticks  PASS
  Tasks: last row clears toolbar PASS         Tasks: last row clears toolbar PASS
  Tasks: Escape closes panel    PASS          Tasks: Escape closes panel    PASS
  Tasks: Tab stays in panel     PASS          Tasks: Tab stays in panel     PASS
  Recurring: Escape closes editor PASS        Recurring: Escape closes editor PASS
  Modals: Escape closes, no action PASS       Modals: Escape closes, no action PASS
  Modals: Tab stays inside      PASS          Modals: Tab stays inside      PASS
  Plan: closed answer dropped   PASS          Plan: closed answer dropped   PASS
  Plan: retry sends only failed PASS          Plan: retry sends only failed PASS
  Board: dates across DST       PASS          Board: dates across DST       PASS
  Voice: goal/project/recurring PASS          Voice: goal/project/recurring PASS
  Recurring: push keeps schedule PASS         Recurring: push keeps schedule PASS
  Tasks: no project keeps my goal PASS        Tasks: no project keeps my goal PASS
  Auto-categorize: keeps links  PASS          Auto-categorize: keeps links  PASS
  Double tap: one of each made  PASS          Double tap: one of each made  PASS
  Failed action says so         PASS          Failed action says so         PASS
  Reflection: failed checkpoint keeps draft PASS  Reflection: failed checkpoint keeps draft PASS
  Subtasks: bulk complete closes them PASS   Subtasks: bulk complete closes them PASS
  Subtasks: delete + restore with parent PASS Subtasks: delete + restore with parent PASS
  Subtasks: no-subtask delete quiet PASS     Subtasks: no-subtask delete quiet PASS
  Goals: tick on a parent asks  PASS          Goals: tick on a parent asks  PASS
  Work view: archived project tasks PASS      Work view: archived project tasks PASS
  Bulk Section: move re-dates   PASS          Bulk Section: move re-dates   PASS
  Plan: dateless move keeps date PASS         Plan: dateless move keeps date PASS
  Reflection: partial apply retry PASS        Reflection: partial apply retry PASS
  Help: nightly re-sort section PASS          Help: nightly re-sort section PASS
  Help: digest catch-up line    PASS          Help: digest catch-up line    PASS
  Failed load: message + Retry  PASS          Failed load: message + Retry  PASS
  Focus: typing survives a save PASS          Focus: typing survives a save PASS
  Focus: late save, other week  PASS          Focus: late save, other week  PASS
  Panels: late list stays out   PASS          Panels: late list stays out   PASS
  Preview: late click dropped   PASS          Preview: late click dropped   PASS
  Calendar: overdue on today    PASS          Calendar: overdue on today    PASS
  Calendar: old overdue listed  PASS          Calendar: old overdue listed  PASS
  Board: no empty filter bar    PASS          Board: no empty filter bar    PASS
  Voice: failed upload keeps audio PASS       Voice: failed upload keeps audio PASS
  Voice: failed Add keeps list  PASS          Voice: failed Add keeps list  PASS
  Strength: failed writes say so PASS         Strength: failed writes say so PASS
  Tier page: capture files there PASS         Tier page: capture files there PASS
  Nav badge: real Inbox count   PASS          Nav badge: real Inbox count   PASS
  Bulk/Delete: done lists + ring PASS         Bulk/Delete: done lists + ring PASS
  Settings: Undo updates counts PASS          Settings: Undo updates counts PASS
  Board: previews refresh       PASS          Board: previews refresh       PASS
  Calendar: Later group         PASS          Calendar: Later group         PASS
  Calendar: no Later when none  PASS          Calendar: no Later when none  PASS
  Digest: overdue Today once    PASS          Digest: overdue Today once    PASS
  Reload guard: idle pages quiet PASS         Reload guard: idle pages quiet PASS
  Reload guard: open panel busy PASS          Reload guard: open panel busy PASS
  Text: fields stop at limit    PASS          Text: fields stop at limit    PASS
  Text: long capture says why   PASS          Text: long capture says why   PASS
  Text: long import line fits   PASS          Text: long import line fits   PASS
  Help: corrected sections      PASS          Help: corrected sections      PASS
  Bin: done on a deleted task refused PASS    Bin: done on a deleted task refused PASS
  Links: type change drops project PASS       Links: type change drops project PASS
  Links: bad pick says why      PASS          Links: bad pick says why      PASS
  Utilities: tech-debt polls    PASS          Utilities: tech-debt polls    PASS
  Utilities: 429 says wait      PASS          Utilities: 429 says wait      PASS
  Capture: box gets its own row PASS         Capture: box gets its own row PASS
  Fields: 16px, no iOS zoom     PASS          Fields: 16px, no iOS zoom     PASS
  Contrast: selected/fills/previews PASS     Contrast: selected/fills/previews PASS
  Re-open menu over the cards   PASS          Re-open menu over the cards   PASS
  Swipe shows Move/Delete       SKIP (touch)  Swipe shows Move/Delete       PASS
  Bulk toolbar one row          PASS          Settings table scrolls        PASS
  Nav: whole bar pinned (unchanged) PASS      Nav: only the tabs pinned     PASS
  Projects: bulk menus on screen PASS         Projects: bulk menus on screen PASS
  Projects: bulk checkbox on card PASS        Projects: bulk checkbox on card PASS
  Scan/Import: review rows fit  PASS          Scan/Import: review rows fit  PASS
  Tap targets: sizes unchanged  PASS          Tap targets: 44px / 24px floor PASS
  Keyboard: cards/rows/lines open PASS        Keyboard: cards/rows/lines open PASS
  Calendar: + adds on that day  PASS          Calendar: + adds on that day  PASS
  Files: picker by keyboard     PASS          Files: picker by keyboard     PASS
  Panels: Tab past Completed    PASS          Panels: Tab past Completed    PASS
  Menus: arrows + Escape        PASS          Menus: arrows + Escape        PASS
  Skip link: lands below nav    PASS          Skip link: lands below nav    PASS
  Quick actions: Move ▾ on Tab  PASS          Quick actions: always shown   PASS
  Parent picker: arrows + Enter PASS          Parent picker: arrows + Enter PASS
  Bulk chip: a button           PASS          Bulk chip: a button, 44px     PASS
  Auto-categorize: late answer dropped PASS   Auto-categorize: late answer dropped PASS
  Auto-categorize: partial apply reloads PASS Auto-categorize: partial apply reloads PASS
  Repeat labels: words, not raw values PASS   Repeat labels: words, not raw values PASS
  Projects: goalless drop drops inherited goal PASS  Projects: goalless drop drops inherited goal PASS
  Board: title click opens, Move ▾ PASS       Board: row under title (unchanged) PASS
  Panel: deleted task shows Restore PASS      Panel: deleted task shows Restore PASS
  Reflection: unsaved finish keeps text PASS  Reflection: unsaved finish keeps text PASS
  Import undo: subtasks go + come back PASS   Import undo: subtasks go + come back PASS
  Section move: unfitting date dropped PASS   Section move: unfitting date dropped PASS
  Voice: failed Add adds nothing, retry once PASS Voice: failed Add adds nothing, retry once PASS
  Dark theme: no light leftovers PASS         Dark theme: no light leftovers PASS
  Reload guard: review screens busy PASS      Reload guard: review screens busy PASS
  Recycle bin: projects counted PASS          Recycle bin: projects counted PASS
  Print: overdue listed once   PASS          Print: overdue listed once   PASS
  Bin: bulk-deleted subtask listed PASS       Bin: bulk-deleted subtask listed PASS
  Batch: unfit link dropped, said PASS        Batch: unfit link dropped, said PASS
  Projects: retype takes its tasks PASS       Projects: retype takes its tasks PASS
  Pickers: projects of own type PASS          Pickers: projects of own type PASS
  Copper buttons: dark text     PASS          Copper buttons: dark text     PASS
  Scan: review names its kind   PASS          Scan: review names its kind   PASS
  Scan: fields reach the save   PASS          Scan: fields reach the save   PASS
  Review rows: every control named PASS       Review rows: every control named PASS
  Rough titles: stay on screen  PASS          Rough titles: stay on screen  PASS
  Architecture: gate tables (unchanged) PASS  Architecture: gate tables as cards PASS
  Subtasks: only under an open task PASS      Subtasks: only under an open task PASS
  Undo/bin: added subtasks counted PASS       Undo/bin: added subtasks counted PASS
  Reflection: saved review, no call PASS      Reflection: saved review, no call PASS
  Sage/route chips: dark text   PASS          Sage/route chips: dark text   PASS
  Reflection: archive names pauses PASS      Reflection: archive names pauses PASS
  Archived links: one label    PASS          Archived links: one label    PASS
  Pop-ups: focus in and back   PASS          Pop-ups: focus in and back   PASS
  Cards: title opens by keyboard PASS        Cards: title opens by keyboard PASS
  Calendar: + adds to a section PASS         Calendar: + adds to a section PASS
  Goals: BAU fits both sides   PASS          Goals: BAU fits both sides   PASS
  Status page: reads prod health PASS        Status page: reads prod health PASS
  Calendar: iCloud events + details PASS     Calendar: iCloud events + details PASS
  Calendar: iCloud failure says so PASS      Calendar: iCloud failure says so PASS
  Calendar: no iCloud, no strip  PASS        Calendar: no iCloud, no strip  PASS
  Day strip: first event + link PASS        Day strip: dot, box is link PASS
  Recurring: Start on set/clear PASS         Recurring: Start on set/clear PASS
  Reflection: combine bar below nav PASS      Reflection: combine bar below nav PASS
  Recurring: paused row + Resume PASS         Recurring: paused row + Resume PASS
  Recurring: deleted row gone   PASS          Recurring: deleted row gone   PASS
  Recurring: archive pause reason PASS        Recurring: archive pause reason PASS
  Sign in: interrupted says so  PASS          Sign in: interrupted says so  PASS
  Strength: resistance number pad PASS        Strength: resistance number pad PASS
  Goals: progress bars          PASS          Goals: progress bars          PASS
  Goals: filter category        PASS          Goals: filter category        PASS
  Goals: filter priority        PASS          Goals: filter priority        PASS
  Goals: filter status          PASS          Goals: filter status          PASS
  Goals: drag project to goal   PASS          Goals: drag project to goal   PASS
  Goals: drop on collapsed card PASS          Goals: drop on collapsed card PASS
  Goals: No-goal zone unassign  PASS          Goals: No-goal zone unassign  PASS
  Goals: flatten move confirms  PASS          Goals: flatten move confirms  PASS
  Goals: 1-goal move is silent  PASS          Goals: 1-goal move is silent  PASS
  Goals: template moves too     PASS          Goals: template moves too     PASS
  Goals: archived filter        PASS          Goals: archived filter        PASS
  Goals: Archive/Unarchive      PASS          Goals: Archive/Unarchive      PASS
  Goals: hard-delete gating     PASS          Goals: hard-delete gating     PASS
  Goals: archive pauses tmpl    PASS          Goals: archive pauses tmpl    PASS
  Goals: no-tmpl archive quiet  PASS          Goals: no-tmpl archive quiet  PASS
  Goals: linked task opens panel PASS         Goals: linked task opens panel PASS
  Goals: panel focus in and back PASS         Goals: panel focus in and back PASS
  Goals: completed section     PASS          Goals: completed section     PASS
  Goals: Escape closes top panel PASS         Goals: Escape closes top panel PASS
  Projects: drag task to card   PASS          Projects: drag task to card   PASS
  Projects: archive pauses tmpl PASS          Projects: archive pauses tmpl PASS
  Projects: no-tmpl archive quiet PASS        Projects: no-tmpl archive quiet PASS
  Projects: task line opens panel PASS        Projects: task line opens panel PASS
  Projects: panel focus in and back PASS      Projects: panel focus in and back PASS
  Projects: active/done counts PASS          Projects: active/done counts PASS
  Projects: completed section  PASS          Projects: completed section  PASS
  Projects: last row clears toolbar PASS      Projects: last row clears toolbar PASS
  Projects: Escape closes top panel PASS      Projects: Escape closes top panel PASS
  Review: Keep                  PASS          Review: Keep                  PASS
  Review: Freeze                PASS          Review: Freeze                PASS
  Review: Snooze                PASS          Review: Snooze                PASS
  Settings: stats               PASS          Settings: stats               PASS
  Settings: undo names paused tmpl PASS       Settings: undo names paused tmpl PASS
  Settings: no-tmpl undo quiet  PASS          Settings: no-tmpl undo quiet  PASS
  Settings: Siri token make/copy/revoke PASS  Settings: Siri token make/copy/revoke PASS
  Help: Siri setup, answer + add PASS         Help: Siri setup, answer + add PASS
  Help: Siri step cards + Copy  PASS          Help: Siri step cards + Copy  PASS
  Help: Shortcuts one command   PASS          Help: Shortcuts one command   PASS
  Help: Connect Claude reads    PASS          Help: Connect Claude reads    PASS
  Help: Claude goals + projects PASS          Help: Claude goals + projects PASS
  Import: button click          PASS          Import: button click          PASS
  Import: dated row tier locked PASS          Import: dated row tier locked PASS
  Import: late parse dropped    PASS          Import: late parse dropped    PASS
  Import: Parse after Start Over PASS         Import: Parse after Start Over PASS
  Voice: dated row tier locked  PASS          Voice: dated row tier locked  PASS
  Scan: radio toggle            PASS          Scan: radio toggle            PASS
  Scan: upload area             PASS          Scan: upload area             PASS
  Recycle bin: batch entries    PASS          Recycle bin: batch entries    PASS
  Recycle bin: Empty Bin btn    PASS          Recycle bin: Empty Bin btn    PASS
  Recycle bin: restore deleted  PASS          Recycle bin: restore deleted  PASS
  Recycle bin: purge names paused PASS        Recycle bin: purge names paused PASS
  Print: tier grouping          PASS          Print: tier grouping          PASS
  Architecture: diagrams readable PASS        Architecture: diagrams readable PASS
  Architecture: no zoom buttons PASS          Architecture: full-screen view PASS
  Viewport parity (sw≤iw)       PASS          Viewport parity (sw≤iw)       PASS

  Status: ALL PASS | <N> FAIL (list failures)
  ```

  **Viewport parity row (added 2026-04-30 from #138 audit):** at the
  end of every Phase 6 regression on the changed page(s), assert
  `document.documentElement.scrollWidth <= window.innerWidth` at BOTH
  viewports. This is the load-bearing horizontal-overflow check —
  catches the #138 D-B1 class of `1fr`-without-`minmax(0,...)`
  CSS-grid bug where long content blows out a track and shoves
  siblings off-screen. Easy to forget when the seeded dev data has
  short titles; the prod-smoke regression test in
  `tests/e2e-prod/smoke.spec.js` "/calendar does not horizontally
  overflow at desktop 1280×800 (#138 D-B1)" is the mechanical guard,
  but the manual Phase 6 row is the discipline.

  Mark each test PASS, FAIL, or SKIP (with reason). Any FAIL means the
  change is not ready to commit — fix and re-test before proceeding.

  **Updating the test checklist when adding features:**

  When a new feature adds a page, UI element, or user interaction, you
  MUST add corresponding functional check lines to the checklist above
  (steps 6–14) AND to the Regression Test Report template. This ensures
  every feature is tested on every future change. Examples:
  - New "Calendar" page → add the next step number and two report rows
  - New "drag to reorder" interaction on Tasks → add a line under step 6
  - New filter on Goals → add a line under step 7

  **Include in the SOP Compliance Report** under Phase 6 (Regression).

- **SOP Compliance Report** (mandatory at the end of every change):

  **Timing rule (PR43 user feedback, 2026-04-27):** print the report
  ONLY AFTER ALL of Phase 8 is complete — DEPLOY GREEN + monitor
  window passed + prod smoke green. Do NOT print interim reports
  with `[⏳] AWAITING` placeholders. One clean checklist per PR,
  with every phase resolved. The auto-template emitted by
  `validate_deploy.py` (PR41) is the natural moment — it fires after
  the deploy + monitor finishes; fill in Phase 1-7 and the smoke
  result, then print.

  After every discrete change — not just the final commit of a session —
  print an **SOP Compliance Report** showing exactly which SOP phases ran
  and their status. This is in addition to the Quality Gate Report and
  Deploy Validation Report. A visible checklist makes it impossible to
  quietly skip a step (e.g. forgetting to update ARCHITECTURE.md when the
  topology changed).

  **This rule failed 7× in the 2026-04-20 sprint** (#28–#34 shipped
  without rendered SOP reports; status instead got inlined into commit
  messages — which is NOT equivalent, because the checklist discipline
  is the entire point of the ceremony). If a change is worth a commit,
  it is worth 30 seconds to render the report. No exceptions for
  "small changes" — small changes are exactly the ones where a skipped
  ARCHITECTURE update or a forgotten Phase 6 slips through.

  **Treat a missing SOP report as a `[❌]` — the change is not done.**
  Not a `[⏭️]`. Go back, write it, then consider the change complete.

  **Status indicators:**
  - `[✅]` — done and passed
  - `[⏭️]` — skipped (N/A) with reason
  - `[❌]` — failed or not done (change is NOT complete)

  Use this exact format, adapting the one-line description and phases to
  the actual work done:

  ```
  SOP Compliance Report — <one-line description>
  ──────────────────────────────────────────────────
  Phase 1  Planning
    [✅] Checked backlog                        <backlog item or reason>
    [✅] Scoped work                            <brief scope>
    [✅] Identified affected files              <file list>
  Phase 2  Git Workflow
    [✅] Pulled latest main                     <branch state>
    [✅] Feature branch created                 feature/<name>
    [✅] Small logical commits                  <N> commits: <summaries>
    [✅] PR opened + merged                     PR #<n>, rebase merge
    [✅] Feature branch cleaned up              deleted
  Phase 3  Coding Standards
    [✅] Code changes                           <what changed>
    [⏭️] Frontend changes                       N/A — no UI change
    [✅] Security rules followed                <relevant checks>
  Phase 4  Quality Gates
    [✅] Ruff                                   PASS (0 warnings)
    [✅] Pytest                                 <n> passed, <coverage>%
    [✅] Jest                                   <n> passed, 0 failed
  Phase 5  Tests
    [✅] Tests added/updated                    <what was tested>
    [⏭️] Route tests                            N/A — no new routes
  Phase 6  Regression (UI changes only)
    [✅] Bypass server started                  seed + preview_start
    [✅] Desktop (1280x800)                     all pages pass
    [✅] Mobile (375x812)                       all pages pass
    [✅] Console errors                         0
    [✅] Bypass torn down                       .env.dev-bypass deleted
  Phase 7  Documentation
    [✅] ARCHITECTURE.md                        <what updated or N/A reason>
    [✅] README.md                              <what updated or N/A reason>
    [✅] BACKLOG.md                             <what updated or N/A reason>
    [⏭️] CLAUDE.md                              N/A — no SOP change
  Phase 8  Deploy
    [✅] Deploy validation                      GREEN — <SHA>, all checks ok
    [✅] Error log scan                         PASS (0 server ERROR rows since deploy start)
    [✅] Post-deploy smoke test                 <what was verified>
  Summary: <N> done, <N> skipped (N/A), <N> not done
  Commits: <SHA list>
  ```

  **Rules:**
  - `[⏭️]` is acceptable ONLY with a short reason after it.
  - Never mark `[✅]` for a step that wasn't actually done.
  - Any `[❌]` means the change is not complete — fix and re-run.
  - If ARCHITECTURE.md or README.md needed updating and didn't get it,
    mark `[❌]` and the change is blocked.
  - **Phase 6 is mandatory for any UI/frontend change.** For non-UI
    changes, skip the entire phase with `[⏭️] N/A — no UI change`.
  - **Bypass status check:** before printing the report, verify
    `.env.dev-bypass` does not exist by running `ls .env.dev-bypass`
    (should return "no such file"). If the file still exists, mark
    `[❌]` on the bypass row — **do not commit** until it's deleted.

---

## Testing Requirements

### Anti-pattern #3 — string-matching source instead of exercising the path

**Incident 2026-04-27 (PR47 → PR49):** Shipped client-side error-path
code with only this prod-smoke "test":

```js
expect(text).toContain('redirect: "manual"');
expect(text).toContain("opaqueredirect");
```

This is THEATER. It asserts the literal characters appear in the
bundled source. A syntactically-valid but semantically-broken version
of the same code passes too. The shipped bug (false-positive prompt +
hung reload) hit the user immediately on the next deploy.

**Rule:** for any new client-side function with non-trivial branches
(error handling, retry logic, classification, URL building, etc.):

1. Extract the pure logic into `static/<name>_helpers.js` with the
   dual-export pattern (`window.<name>Helpers` browser-side,
   `module.exports` Node/Jest-side). Same pattern as
   `parse_capture.js`, `filter_helpers.js`, `api_helpers.js`.
2. Write a Jest test that mocks the inputs and asserts the OUTPUTS.
3. Prod-smoke string-matches are a NICE-TO-HAVE belt-and-braces
   that catch a future revert dropping the wiring entirely. They are
   NEVER a substitute for an actual logic test on a non-trivial branch.

**Mechanical gate:** `scripts/check_no_string_match_only_tests.py`
fails when a test file in `tests/e2e-prod/` adds a new test that ONLY
does `expect(text).toContain(<JS literal>)` against fetched `/static/*.js`
without any other behavioral assertion. Wired into `run_all_gates.sh`
as gate 8d.

**Gate 8e (#347):** `scripts/check_e2e_assertion_shape.py` hard-fails
on two more shape-not-success forms, across every `tests/e2e*/` spec: a
test NAMED drag/drop whose body never drags, and a pass-through
`page.route` (`route.continue`/`fallback`) that reads `.url()` but never
checks a response status. If a name says "drop" in the plain-English
sense, opt the test out with `// lint-347: <reason>` in its body.

### Required test coverage

- **Flask route tests** — 200 / 400 / 422 cases for every endpoint
- **Database model tests** — CRUD operations, constraint validation, enum
  boundaries, foreign key behavior
- **Auth tests** — Google OAuth flow, unauthorized access rejection,
  single-user lockdown verification (email must match `AUTHORIZED_EMAIL`)
- **Email digest tests** — mock the SMTP sender (`_smtp_send`), verify
  digest content and format, verify sensitive fields (incl. the SMTP
  password) never leak into logs or output
- **Encryption tests** — verify sensitive fields are encrypted at rest and
  never logged in plaintext
- **Import parser tests** — OneNote text parsing, Excel goals parsing,
  duplicate detection, malformed input handling
- **Image scan tests** — mock Google Vision and Claude API, verify images
  never persist to disk or DB, verify task candidate parsing
- **PWA / browser API tests** — any feature using a browser-only API
  (Web Speech, Notifications, etc.) must be manually smoke-tested in the
  installed PWA standalone view, not just the browser tab. Verify error
  states (permission denied, API unavailable) show clear user feedback.

---

## Security Rules

- Never log or print sensitive fields (email addresses, API keys, tokens,
  session cookies, OAuth state)
- Always encrypt sensitive config before storing in DB (Fernet)
- Always validate that the authenticated user matches `AUTHORIZED_EMAIL`
  before serving any data — enforce at the route decorator level
- Never commit `.env` or secrets to git — `.env` is in `.gitignore` from day one
- All user input sanitized before DB insertion
- Images are processed in memory only — never written to disk or DB
- Uploaded FILES are processed in memory only on the server — never
  written to server disk or the DB. #328 added reflection context
  documents (PDF / .docx / .xlsx / .txt / .md / image, via
  `reflection_context_service.py`): the upload is decoded to text in
  memory and the bytes are dropped; only the EXTRACTED TEXT is persisted
  (`reflections.context_files`). Same rule as `/scan` and `/import`.
  A document's text is UNTRUSTED input on a prompt path that can propose
  `delete` actions — keep it fenced and labelled data-not-instructions,
  and keep the human confirm step as the real control. See ADR-037.
- Audio (voice memo, reflection) is processed in memory only ON THE
  SERVER — never written to server disk or the DB. #327 narrowed this:
  in-flight reflection audio IS buffered transiently on the USER'S OWN
  DEVICE (browser IndexedDB, `static/audio_buffer.js`) so an evicted
  tab doesn't lose a 30-min recording. That copy is deleted on
  transcription / Done / Cancel and purged after 24h. Do NOT re-widen
  the claim to "never written to disk" — see the #327 ADR.
- Google Vision and Claude API calls are server-side only — browsers never
  talk to those APIs directly
- Session tokens expire after 30 days of inactivity (sliding)
- HTTPS enforced via Flask-Talisman in all environments except local dev

---

## Boundary Safety

- **Python → SQL**: always use SQLAlchemy ORM, never raw string queries
- **Python → HTML**: always use Jinja2 auto-escape (never disable it)
- **Python → Email**: sanitize task content before inserting into digest
- **Python → Shell**: no shell commands built from user input, ever
- **Browser → External APIs**: never — all third-party calls are server-side

---

## Naming Conventions

- **Routes**: kebab-case (`/weekly-review`, `/print-view`)
- **Python functions**: snake_case
- **DB columns**: snake_case
- **JS functions**: camelCase, prefixed by view area
  (`taskCard*`, `goalBadge*`, `inboxTriage*`)
- **Python classes**: PascalCase
- **Constants / env vars**: UPPER_SNAKE_CASE

---

## File Structure Conventions

- One route file per major feature area: `auth`, `tasks`, `goals`, `digest`,
  `import`, `scan`
- **Models** in `models.py` — no business logic, just schema
- **Business logic** in service files: `task_service.py`, `goal_service.py`,
  `digest_service.py`, `scan_service.py`
- **Templates** follow feature naming: `tasks/index.html`, `goals/index.html`
- **Static assets** grouped by purpose: `app.js`, `capture.js`, `style.css`

---

## Documentation Rules

- `BACKLOG.md` is updated every session — move items between sections, never
  delete them
- `ARCHITECTURE.md` is regenerated whenever system topology changes
- `README.md` reflects current setup steps and current feature list
- New environment variables must be documented in README.md the same commit
  they are introduced

### User-facing documentation fact-check rule (mandatory)

Any user-facing documentation — the in-app `/docs` page, README feature
descriptions, help / tooltip / placeholder copy shown to end users —
must be **verified against code**, not invented from memory or inferred
from a feature's purpose.

**Process when drafting a new user-facing doc section:**

1. Identify every factual claim (tier list, hint syntax, time window,
   default value, error message, keyboard shortcut, cron time, error
   text, button label behavior).
2. Read the actual source file(s) to confirm each claim.
3. Draft the prose.
4. Attach a **fact-check table** to the review message sent to the
   user — one row per claim, citing `file:line`. Example:

   | Claim in draft | Source | Line |
   |---|---|---|
   | "#today sets tier to Today" | static/parse_capture.js | 62 |
   | "Default tier is Inbox" | static/parse_capture.js | 18 |

5. User reviews the prose AND can spot-check any row. The fact-check
   table is **review-only** — it does NOT ship to the user-facing doc.

**If a claim can't be tied to a source**, flag it explicitly in the
review ("I believe X but couldn't find the source — can you confirm?").
Never silently ship an unsourced claim.

**Scope — this rule APPLIES to:**
- `templates/docs.html` (in-app `/docs` page)
- README.md user-facing Feature descriptions
- Tooltip / placeholder / help-text / toast / error copy shown to end
  users
- ADRs describing current user-visible behavior

**Scope — this rule does NOT apply to:**
- `ARCHITECTURE.md` (dev-facing; already guarded by
  `scripts/arch_sync_check.py`)
- `CLAUDE.md` / `BACKLOG.md` / commit messages (intent + rationale,
  not shipped-to-user truth)
- Code comments (already adjacent to the source of truth)

**Why:** app behavior drifts — tier names change, hashtag sets expand,
auto-fill rules shift, cron times get retuned. A single wrong rule in
a user doc undermines trust in the whole page. This rule cannot be
automated — `run_all_gates.sh` can't know which prose line corresponds
to which code path. The gate IS the human walk-through of the
fact-check table. Missing that walk-through = violation.

### Backlog completion gate (mandatory)

A backlog item is **NOT** marked ✅ complete in `BACKLOG.md` until BOTH:

1. **Pre-deploy gates pass**: ruff, pytest with coverage floor, jest,
   local Playwright. **ALL of them. Always.** There is no "when
   applicable" — the judgment call always errs toward skipping. See
   anti-pattern #2 below. Run via `bash scripts/run_all_gates.sh`.
2. **Post-deploy validation passes**: `python scripts/validate_deploy.py`
   returns DEPLOY GREEN with the new SHA, AND `npm run test:e2e:prod`
   passes against the live URL for any change that could affect
   HTTP-served behavior (any Python, template, or route change).

Until both are green, the backlog row uses status `🔄 IN PROGRESS — <what's
done, what's pending>` not ✅. The reason: a feature that's "code complete"
but not running on Railway hasn't actually shipped, and marking it complete
hides that risk from the next session's planner.

If a feature is purely doc-only (no code change to deploy), only the
pre-deploy gate applies — but this is rare; almost any code change requires
post-deploy verification.

### Anti-pattern #2: skipping gates that "can't fail on this change"

**Incident 2026-04-18 (voice memo iOS Safari content-type fix):** A
small backend regex fix in `voice_api.py` passed ruff + pytest, was
committed + merged + deployed, and reported "done" — but jest, local
Playwright, and prod Playwright were silently skipped. The skipped
gates would not have caught a bug in this specific change, but their
absence violated the gate rule and normalized under-testing.

Why this happens:
- "Small backend fix" triggers a `mental shortcut: "Jest tests JS, this
  is Python, Jest can't catch anything here"`.
- Hotfix urgency (user is blocked) pressures shipping over discipline.
- Rules phrased with judgment language (*"when applicable"*) invite
  this erosion.

Rules going forward:
- Run `bash scripts/run_all_gates.sh` before every commit. Full stop.
- The script runs ruff + pytest + jest + local Playwright in order.
  Zero human-judgment calls about which gates "apply."
- If a gate genuinely cannot run in this environment (e.g. node not
  installed on a mac without node dev setup), the commit message must
  include a `Gates-skipped: jest (no node env)` trailer. Silent skip
  is an SOP violation.

### Pre-commit checklist (mandatory)

Before `git commit` on a feature branch:

```
bash scripts/run_all_gates.sh
```

The script exits 0 only if ALL gates pass. Paste the tail (at minimum
the "ALL GATES GREEN" line and any gate that printed a summary) into
the bottom of your commit message, after a blank line, like:

```
<commit message body>

Gates:
  ruff: PASS
  pytest: 903 passed, 89% coverage
  jest: 34 passed
  playwright-local: 23 passed
```

Any skipped gate in this trailer requires a one-line reason.

### Cascade check — when you change X, what else must change?

A surprising number of bugs come from "I updated the code but forgot
to update the comment / test / docstring / README / ADR." This table
is the explicit checklist. After every change, walk it line by line.
Mark each row in the SOP Compliance Report (Phase 3 or new Phase 3b)
as ✅ done / ⏭️ N/A:

| If you changed... | Then also update / verify |
|---|---|
| An auth decorator (`login_required`, validator-cookie path, dev-bypass gates) | Module docstrings of all auth files (auth.py, auth_api.py, validator_cookie.py) so scope claims still match; add a test asserting the new boundary; consider whether an ADR-supersede is needed |
| Any code reading or writing env vars | README.md env-var table; `.env.example`; `scripts/docs_sync_check.py` passes (it will catch missed README rows) |
| A new file-upload endpoint | Use `utils.validate_upload(request, field_name=..., allowed_mime=..., max_bytes=...)` (ADR-025) — handles MIME whitelist with codec-param normalization (incl. iOS Safari colon quirk), size check, empty-file guard, and consistent 400/413/422 error shapes. `MAX_CONTENT_LENGTH` covers the global cap; the helper's `max_bytes` is a tighter per-endpoint refinement. Add oversize + empty + bad-MIME tests at the route level. |
| A new external API caller (Whisper, Claude, Vision, etc.) | Route through `egress.safe_call_api(url=..., headers=..., vendor=...)` — never raw `requests.post` (ADR-023). Key goes in `Authorization` or vendor-specific header NEVER in URL query string (ADR-007); `scrub_sensitive` regex covers the key format; add a `test_strips_<vendor>_key` test in test_logging.py. If the URL is user-controlled, use `egress.safe_fetch_user_url` instead (SSRF defense per ADR-006). |
| A new HTTP route that mutates state | `@login_required` (real OAuth — validator cookie won't authenticate POST/PATCH/DELETE/PUT); **declare it POST/PATCH/DELETE/PUT only — NEVER add GET to a `methods=[...]` list on a state-mutating route** (#190). A state-mutating GET is a CSRF surface: `SameSite=Lax` does NOT block top-level cross-origin GETs, so a malicious page's `<img src="https://app/that-route">` silently fires it. This is exactly what #185 fixed on `/logout`. If a mutating action genuinely needs to be reachable from a plain link, make the link a POST `<form>` button. Also: rate-limited if user-controlled (`@limiter.limit(...)` per ADR — see the rate-limit cascade row); input validated; CSRF token not strictly needed (single-user) but think about it |
| A new HTTP route that reads state | `@login_required`; validator cookie WILL authenticate it on GET — that's intentional but document if the route exposes anything sensitive |
| A new static asset (CSS/JS/icon) | `static/sw.js` `APP_SHELL` includes it; `health.py` `EXPECTED_STATIC_FILES` includes it; bump `CACHE_VERSION` |
| A new HTML template / route renderer | Add to nav in `base.html` if user-visible (or capture-bar button if quick-action); set `active_page`; **Phase 6 manual regression** at desktop + mobile — bandit/Playwright don't substitute; **also update `ARCHITECTURE.md`** — new routes change topology and must appear in the Components + Data Flows sections AND the Route catalog (`scripts/arch_sync_check.py` enforces this via `run_all_gates.sh` — your commit will fail without the catalog update). The `/architecture` page (#42) re-renders ARCHITECTURE.md inline AND auto-generates the route catalog from `app.url_map`, so updating ARCHITECTURE.md flows to the live page automatically — no double-write needed for those bits. |
| A new background job (APScheduler cron, at-startup gate, etc.) | Update `ARCHITECTURE.md` Components section — the diagram's scheduler box and the Components list should reference the job by id + what it does; add to the Data Flows section if the job triggers user-observable changes; **literal `job_id` must appear in the Route catalog** (arch_sync_check enforces) |
| A new API endpoint (`@bp.get/post/…`) under `/api/…` | Update `ARCHITECTURE.md` Data Flows section with the request→response flow; **literal URL pattern must appear in the Route catalog** (arch_sync_check enforces) |
| A new database column / enum member | Update `ARCHITECTURE.md` PostgreSQL box in the diagram to list the new column / enum member; update the matching Components bullet. The ER diagram on `/architecture` (#42) is auto-generated from `db.Model.registry` so the schema view updates automatically. If the column is also user-visible (new tier, new field on the detail panel), update `templates/docs.html` (Help) per the User-visible behavior row below. |
| **A new SQLAlchemy `db.Model` subclass** (new table, e.g. a `Note` model) | The ER diagram on `/architecture` (#42) auto-detects the table, BUT the visual color grouping is hand-curated (#43): add the new table name to `_ER_TABLE_GROUPS` in `architecture_service.py` (`"core"` for user-facing entities, `"ops"` for system records, `"auth"` for token storage), AND to `_ER_TABLE_ORDER` so it clusters near related tables. ALSO add a per-table entry to `_SCHEMA_DESCRIPTIONS` (#44) with `blurb` + `columns: {col_name: {desc, notes, fk_target?}}` so the plain-English per-table card renders. Tests `test_every_model_table_has_a_group` + `test_every_column_has_a_description` will fail otherwise (drift gates). |
| **A new column on an existing `db.Model`** (incl. SQLAlchemy 2.0 `mapped_column(` / `Mapped[`, not just legacy `db.Column(`) | If the column should appear on the `/architecture` per-table card (#44 — i.e. it's not in `_HIDDEN_ER_COLUMNS = {id, created_at, updated_at}` or `_DESCRIPTION_OPTIONAL_COLUMNS`), add a description to `_SCHEMA_DESCRIPTIONS[table]['columns'][col_name]` — defined in `architecture_schemas.py` (re-exported via `architecture_service.py`); `grep -rn "_SCHEMA_DESCRIPTIONS ="` to find the real definition site. For FK columns, include `fk_target` so the "→ links to" text renders. The drift-gate test `test_every_column_has_a_description` fails if a column has no entry. |
| **A new gate added to `scripts/run_all_gates.sh`** (or a new drift-prevention check) | Update the "11 quality gates" table OR the "Drift-prevention gates" table on `/architecture` (#54) — the in-app testing docs section. Both tables live in `templates/architecture.html`. If the new gate ties to a specific bug it prevents, document that pairing in the Prevents-recurrence-of column so future-you knows why it's there. Also add to the Engineering details collapsible at the bottom of that section if the run-command syntax changed. |
| **User-visible behavior** (capture-bar shortcut, tier rule, voice memo prompt behavior, recurring spawn timing, error message shown to user, button label, time window the user sees, new feature affordance) | Update `templates/docs.html` (the Help page, #33/#40) — find the section that documents this behavior, update it, walk the user-facing fact-check SOP per CLAUDE.md (every claim cited to `file:line`). If the behavior is genuinely new, add a section. Verify at desktop + mobile in Phase 6. The fact-check SOP exists because user-facing copy that drifts from code is a worse bug than missing copy. |
| **A process flow that has a sequence diagram on `/architecture`** (today: recurring spawn, voice memo, auth — others added later by editing `templates/architecture.html`) | The Mermaid sequence diagram in `templates/architecture.html`. Diagram steps must match the actual code path (re-walk per the fact-check SOP). The hand-written prose under each diagram must also still be accurate — including the "Related ADRs" list. If you added a new flow worthy of a diagram, draft one + add a TOC entry under the "Process flows" group. |
| A new function called from `static/app.js init()` (or any helper it calls transitively like `renderBoard` → `updateTodayWarning`) | **Null-guard every `document.getElementById` / `querySelector`** that targets a board-specific DOM element. Subpages (`/tier/<name>`, `/completed`, `/goals`, `/projects`, etc.) load `app.js` too, so any unguarded access to an element that only exists on the board will throw and stop init — downstream loaders (loadCompletedTasks, loadCancelledTasks, etc.) won't run. Pattern: `const el = document.getElementById("X"); if (!el) return;` **before** reading any property. Two occurrences so far — updateTodayWarning (2026-04-19 client error + 2026-04-20 /completed Phase 6); don't let it be three. |
| **Extending a feature from one task type to multiple** (e.g. work-only → work + personal, like personal projects extending work-only projects) | grep `type === "work"` AND `type == "work"` (and the personal equivalents) across `static/*.js`, route guards, and templates — find every place the old single-type assumption was hard-coded and decide whether each gate is still valid. Bug #57 (2026-04-25): a stale `type === "work"` in the task-detail save handler silently dropped `project_id` for personal tasks, no error raised, only caught by manual user testing. The fix added a payload round-trip test (`tests/js/unit/task_detail_payload.test.js`) and a Playwright assignment-persistence test — when adding a similar feature in the future, write the round-trip assertion FIRST, then implement. |
| Refactored a security-sensitive function (e.g. broadened a scope, changed an auth check) | Write a new ADR superseding the old one in `docs/adr/`; grep all docstrings/comments for the OLD claim and update them; add a regression test that asserts the new scope |
| Bumped a dependency in requirements.txt or package.json | `pip-audit` / `npm audit` clean; pytest still passes (some bumps break APIs) |
| Added a new SOP rule or process change to CLAUDE.md | Mention it in the next commit message so future sessions notice; consider whether `run_all_gates.sh` can enforce it |
| **Changed this cascade table** (added / removed / edited a row) | Update `.claude/skills/cascade-check/SKILL.md` to match — it's a hand-maintained mirror of this table with NO automated drift gate. The `cascade-check` skill (#258-D) walks the mirror mechanically, so a stale mirror silently skips rows |

If a row triggers and you're not sure how to handle it: STOP, write
a one-paragraph note, and commit-message it. Don't silently skip.

### Threat model (for audit-eye perspective)

Re-read this at the top of every session that touches auth, uploads,
external APIs, logging, or anything that handles user-controllable input.

This app is a **single-user personal tool** with:

- One authorized email (configured via `AUTHORIZED_EMAIL`)
- OAuth session cookies (Google) as the primary auth mechanism,
  **30-day sliding expiry** (`PERMANENT_SESSION_LIFETIME` in `app.py`).
  Originally 24h; widened to 30 days on 2026-05-05 after the user
  reported being forced to re-auth ~hourly. The trade-off: a stolen
  laptop / stolen cookie stays valid for up to a month rather than a
  day — accepted because the device is the user's personal machine
  and `AUTHORIZED_EMAIL` still gates every request. OAuth identity is
  held in the signed (not encrypted) Flask session cookie —
  Flask-Dance uses its default session storage, there is NO
  `flask_dance_oauth` DB table and no Fernet-encrypted token column
  (#188 corrected the docs that claimed otherwise)
- A long-lived signed validator cookie (`validator_token`) for
  automation — read-only access via the `login_required` GET branch
- A scoped **voice-action token** (`voice_action_token.py`, ADR-034,
  #297) for the iOS Shortcut — a `SECRET_KEY`-signed bearer token that
  authenticates ONLY the `/api/voice-review/*` blueprint
  (`@voice_action_or_login`): read the today/overdue/tomorrow queue +
  complete / move-to-{today,tomorrow,next_week,backlog} / cancel a task.
  It is the FIRST non-OAuth credential that can MUTATE, but is
  structurally rejected on every other route (they use `@login_required`,
  which never inspects the bearer). 90-day default; revocable via
  `SECRET_KEY` rotation (all tokens) or `flask revoke-voice-action-token
  <jti>` (one token). The scope-rejection matrix in
  `tests/test_voice_action_token.py` is the load-bearing guard.
  Since #499 (ADR-042) it can also be MINTED (up to 365 days, 5/hour) and
  revoked from `/settings` → Siri voice review, by a real OAuth session
  only — the validator cookie (GET-only) and the voice bearer itself are
  refused (`tests/test_voice_token_settings.py`). So a stolen OAuth
  session can now leave behind a token that outlives it; the card lists
  every token made there (id + dates, never the token) so it shows.
  Since #500 (ADR-043) it can also ADD a task (title, Work / Personal, due
  date; Inbox or the date's section) and RENAME / RE-DATE an open task, via
  `POST /api/voice-review/tasks` and `…/<id>/answer`: both read only `text`,
  which `voice_answer.py` (fixed rules, no AI) turns into one action whose
  own keys alone reach `create_task` / `update_task`
  (`tests/test_voice_answer_api.py` holds the scope checks).
- A scoped **MCP token** (`mcp_token.py`, ADR-044, #522) for the claude.ai
  custom connector — a `SECRET_KEY`-signed bearer token (salt
  `taskmanager-mcp-v1`, 365 days) sent as the connector's Request header
  `authorization: Bearer <token>`. It authenticates ONLY `POST /mcp`
  (`@mcp_token_required`), and `/mcp` accepts nothing else — no OAuth
  session, validator cookie, voice token or dev bypass. Minted offline by
  `scripts/mint_mcp_token.py`; revoked by `flask revoke-mcp-token <jti>`
  (the `mcp_revoked_jtis` denylist) or `SECRET_KEY` rotation. Never in a
  URL. `tests/test_mcp_api.py` holds the scope rows.
  Since #530 (ADR-045) it can also list, create and edit goals and
  projects (no archive, no delete); a project edit that re-types its tasks
  or clears / flattens their goals runs only on a second call with
  `apply_to_tasks: true` (`tests/test_mcp_goal_project_tools.py`).
- An optional Apple **app-specific password** (`ICLOUD_APP_PASSWORD`,
  #371) for the read-only iCloud Calendar reader on `/calendar` — see the
  trade-off below
- External API keys for Google (Vision, OAuth), OpenAI (Whisper),
  Anthropic (Claude); a `BREVO_API_KEY` (Brevo transactional email API)
  for the daily digest, sent over HTTPS via `egress.safe_call_api`
  because Railway blocks outbound SMTP on non-Pro plans (ADR-035,
  replaced SendGrid 2026-07 after its free tier was retired). An
  authenticated-SMTP fallback (`SMTP_*`) also exists but is unusable on
  Railway's plan. The recurring GitHub-Actions audit/backup workflows
  still send alert emails via `SENDGRID_API_KEY` (a separate GH secret,
  migration tracked in backlog #298).

**Realistic attack scenarios to defend against:**

1. **Cookie theft** via malicious browser extension, stolen laptop, or
   network interception — mitigated by `SESSION_COOKIE_SECURE`,
   `HttpOnly`, `SameSite=Lax`, HTTPS-only deploy
2. **API key leak** via logs, error messages, accidental commits —
   mitigated by `scrub_sensitive` regex chain, `.gitignore` covering
   `.env*` and `.flaskenv`, never including keys in URLs
3. **SSRF** from server-side URL fetching (`url-preview`, `scan` if
   we ever add URL inputs) — mitigated by IP-pin + redirect-disable
   in `tasks_api.url_preview` (see ADR-006)
4. **Memory-exhaustion DoS** via huge uploads — mitigated by Flask
   `MAX_CONTENT_LENGTH=30MB` + per-endpoint size checks
5. **Accidental commits of secrets** (.env, cookie files) — mitigated
   by `.gitignore`, would be further mitigated by a gitleaks pre-commit
   hook (TODO)
6. **Validator cookie leak** via a sloppy commit or paste — mitigated
   by 90-day expiry, GET-only scope (no mutations possible), and the
   `SECRET_KEY` rotation kill-switch

**Out of threat model for this app** (different apps would worry
about these — they're not relevant here):

- Multi-tenant data leakage (only one tenant)
- Account takeover of other users (no other users exist)
- Sophisticated APT / nation-state attacker (not a target)
- DDoS at scale (Railway provides basic protection; not worth
  engineering against)

**Things that are technically risky but acceptable trade-offs:**

- `/healthz` is unauthenticated and returns the deployed git_sha
  (deliberate — Railway needs it for health probes). Since #204 it also
  answers the off-Railway status page's browser (CORS for exactly
  `https://shigsdev.github.io`); same body, one more reader
- Validator cookie can read all your tasks/goals for 90 days if
  leaked (read-only, no mutation, rotatable via `SECRET_KEY`)
- `ICLOUD_APP_PASSWORD` (#371, ADR-041) is an Apple app-specific password
  that also opens the user's iCloud Mail and Contacts — the widest
  credential the app holds. Accepted because it is optional (unset = off),
  env-only, scrubbed from logs (Basic auth + its `xxxx-xxxx-xxxx-xxxx`
  shape), and sent only by `egress.safe_call_dav`: PROPFIND / REPORT only,
  https to iCloud's CalDAV hosts only, no redirects. Kill-switch: revoke it
  at account.apple.com. The read-only validator cookie can read calendar
  events via `GET /api/icloud/events`.
- Voice-action token can complete/move/cancel tasks for up to 90 days
  if leaked (ADR-034) — accepted because the action whitelist is tiny
  (no read of unrelated data, no delete, no settings/exports, no auth
  escalation), it's revocable (per-token `jti` denylist or `SECRET_KEY`
  rotation), and this is a single-user app. A strictly larger blast
  radius than the read-only validator cookie, bounded by those four.
  Minting one from `/settings` (ADR-042) needs the OAuth session, which
  can already do far more; the token adds persistence, not reach.
  Since ADR-043 (#500) a leaked token can also add up to 30 tasks a minute
  and rename or re-date open tasks — still no delete, no other field, no
  read beyond the queue, and every change is visible and reversible.
- MCP token (ADR-044, #522; ADR-045, #530) can create tasks, read every
  task's title and notes, and complete / edit / move open tasks, and read,
  create and edit goals and projects (incl. re-typing a project's tasks or
  moving them to another goal), for up to 365 days if leaked — wider than
  the voice token (it reads the whole list), narrower than an OAuth session
  (no delete, cancel or archive, no recurring / settings / exports / auth).
  Accepted because it is revocable per token, rate-limited (60/min),
  audited (`mcp: <action> <task|goal|project> <id>`, never the title), and
  every change is visible (completions, moves and most field edits can be
  undone; an overwritten title, actions or notes, or a flattened goal
  spread, can't). Its value lives in
  claude.ai's connector settings, so it rotates with `SECRET_KEY`
  (Help → Rotate every secret, step 19). Task text reaching Claude chats is
  the point; a title carrying prompt-injection text meets claude.ai's
  per-call confirmation unless the user picked "Always allow".
- `LOCAL_DEV_BYPASS_AUTH` exists at all (acceptable because of the
  four-gate defense including the triple Railway tripwire)

</instructions>
