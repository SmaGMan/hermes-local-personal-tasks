# Completion-relative recurrence and engine override verification

## Scope / capability discovery
`--after-completion-days N` is the completion-relative mode; inspect the live CLI help before use rather than treating an old staging report as the current deployment state. In the source repository (not the installed package), its regression tests are `tests/test_completion_interval.py`; wrapper integration is `tests/test_local_task_completion_wrapper.py`. A staging report establishes candidate behavior only, not installation. Separate candidate evidence, installation verification, and creation/readback of the requested real task.

## Separate recurrence contracts
- Existing `interval` / `--every-days N`: preserve original calendar anchoring from start; late completion skips elapsed scheduled dates.
- New `completion_interval` / `--after-completion-days N`: first occurrence=start, next occurrence=local calendar date of actual completed_at + N days. Store kind and reuse every_days; no new schema columns needed.
- Convert completed_at to the task timezone BEFORE taking `.date()` and adding `timedelta(days=N)`. Never add elapsed UTC hours or N days to the planned occurrence.
- Selection remains connection-backed: preserve the existing pending occurrence, otherwise derive exactly one next candidate from the latest completion. Do not generate backlog for missed intervals.

## Explicit operations / idempotency pitfall
`require_occurrence` historically validates against `occurrence_dates(task,today)`. A completion-dependent schedule cannot be validated by a history-free calendar iterator.
For the new kind only:
1. Validate date syntax and read the requested stored occurrence.
2. Return an already-completed row unchanged for explicit retries, even when a newer occurrence is active. Never let retrying an old date close today's current occurrence or move the next-date anchor.
3. Otherwise compare the key with `current_occurrence(con,task,local_today)` and reject future/noncurrent keys.
4. Materialize only the validated current occurrence inside the existing serialized transaction.
Keep legacy validation order/semantics unchanged. Reuse the shared selection path for complete, snooze, materialize and read-only due.

## Useful black-box test matrix
- Delayed first completion and delayed second cycle: actual completion dates, not schedule dates, anchor each next cycle.
- Due before start / on start; pending remains one occurrence after months overdue.
- London summer UTC date boundary: completion `2026-03-29T23:30Z` is March 30 locally; N=1 activates March 31 at `2026-03-30T23:00Z`.
- Both DST transitions, activation at local midnight rather than 24 hours after completion.
- Completion before first reminder slot allowed on activation day, but not before activation; test explicit and short forms.
- Positive integer and exclusive mode validation; zero/negative/fractional/non-numeric inputs rejected without creating tasks.
- Explicit repeat of old completion while a new current occurrence exists; same-day short retry; one completion event per occurrence.
- Snooze a dynamically computed occurrence, reject a future one, then complete later and anchor from actual completion, not snooze date.
- Pause/resume preserve the same pending key; terminal stop preserves history and rejects resume.
- Race real complete-current, complete-explicit retries and tick subprocesses in multiple cycles; no duplicate events or pending backlog.
- Compare raw DB bytes before/after due with a virtual first occurrence, persisted overdue occurrence, and virtual next occurrence after completion. Preview must not materialize or claim.

## Prove override was actually exercised
An environment variable and green tests alone are weaker than observing process arguments. For both discovery and independent acceptance:
1. Set `TASK_REGISTRY_SCRIPT` to the exact staging path before importing test modules; imported constants/default arguments may capture it at import time.
2. Inspect shared helper imports as well as each suite's ENGINE/SCRIPT variable.
3. In a separate verification runner, install `sys.addaudithook` before running tests. On `subprocess.Popen`, count `args[1][1]` (the Python script argument), allowing non-script subprocesses as appropriate.
4. Run unittest discovery and independently load the acceptance file with importlib in that process. Assert staging calls are nonzero and production calls zero. Allow the named legacy fixture explicitly; it intentionally tests migrations.
5. Save real audit counts and test output. Do not monkeypatch test expectations or route the staging engine through production.

## Safe rollout and verification of the requested task
1. Back up SQLite through its backup API and preserve the current engine. Run the candidate's `init` on a disposable copy of the live DB, comparing every application table before/after; a schema-free feature should not rewrite existing records. Check integrity and foreign keys.
2. Before installation verify that production still matches the engine originally reviewed; install the exact tested bytes with an atomic replacement in the same directory, preserving file mode. Compare installed and reviewed hashes. When an implementer owns staging, use an explicit handoff/frozen candidate so it cannot change while another agent reviews or installs it.
3. From the source repository root (the installed skill does not include `tests/`), run `python -B -m unittest discover -s tests -p 'test*.py' -v`. Include the real wrapper tests as well as acceptance tests.
4. Real wrapper integration may intercept its inner `runpy.run_path` dispatch to inject a temporary `--db` and controlled `--now`, then execute the actual engine. Assert the original dispatch argv before redirecting. Save and restore `sys.argv` because runpy restores argv[0] but does not undo arbitrary reassignment of the whole list. Check before-start silence, first reminder, same-slot dedupe, delayed completion and dynamic next date. This exercises wrapper+engine, not external Telegram delivery.
5. Check for an existing matching task before creation. Snapshot old task rows and history tables, add exactly one real task through the CLI, read it back, and verify kind, interval, start, timezone and inherited reminder slots. Confirm existing rows/history were not modified by creation; account separately for legitimate concurrent scheduler claims rather than overwriting them.
6. Test future behavior of the actual newly created task on a disposable copy of the live DB, never using simulated dates to complete the real task. Confirm the day before is silent.
7. Recheck the existing no-agent cron configuration and errors without changing or duplicating it. The final confirmation should state the first date, completion-based interval, reminder hours/timezone, no-AI mode and copyable `complete TASK_ID`. Historical pass counts and staging checksums are evidence for a particular run, not permanent requirements.

## Evidence / TDD
Save actual stdout+stderr for each RED/GREEN run and preserve pipeline status (`set -o pipefail` with tee). Implement feature slices only after meaningful RED; regression tests that pass immediately need no artificial code change and must be described as characterization rather than demonstrated RED. Save baseline engine, unified diff, production hashes, exact commands and final report under the staging artifact directory.
