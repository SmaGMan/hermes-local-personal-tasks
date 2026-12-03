# Verify the task tracker and its scheduler integration

Use this protocol when changing the engine, wrapper or schedule, or restoring the registry. It describes checks to perform, not checks that have already passed.

## Isolate tests and preserve the existing scheduler

1. Before a change, record existing cron job IDs, schedules, enabled/state fields and delivery routes. Compare those **configuration fields** afterward; `last_run_at` and `last_status` can change during normal operation.
2. The tracker’s reminder job runs alongside other cron jobs. Do not replace those jobs, change the home channel or enable global `mirror_delivery` to handle replies.
3. Before creating a job, look up the registry's existing job by name and current script path. Do not assume the ID in an old report is still valid.
4. If renaming the registry directory, update the paths used by both the CLI and the deployed wrapper. Switch between scheduled runs of the affected job. Verify that both callers still use the same intact SQLite database and that no empty database appeared at the old path. Run tests from the source repository root: `python3 -B -m unittest discover -s tests -p 'test*.py' -v`. The `tests/` directory is not shipped in `skills/local-personal-tasks/`. Put test tasks in a `TemporaryDirectory`; pass global `--db` **before** the subcommand. A controlled `--now` must also precede the subcommand and include a time zone. When testing default paths, isolate the entire `HERMES_HOME` instead.
5. For an existing production database, verify integrity and preservation of records, not emptiness. Expect an empty registry only at initial deployment when no real tasks were requested. Never clear a database for a smoke test.

## Regression matrix

| Case | Expected result |
|---|---|
| One-time task | Silent before activation. After `complete`, it does not reappear the following month. |
| Monthly recurrence | Completing one occurrence does not disable the next. Months follow the calendar anchor, not the date when the user marked a payment or other task complete. |
| Completion-relative interval | `--every-days N` stays anchored to `--start`. With `--after-completion-days N`, the first occurrence is `--start`; the next is N **calendar days** after the actual completion date in the task's time zone, not N × 24 elapsed hours. |
| Overdue task | Only one current occurrence remains open; missed periods do not accumulate. |
| Short month | Days 29–31 clamp to month-end when necessary; the original anchor returns when possible. Respect the explicit start date. |
| Time zone | The `HH:MM` threshold and daily deduplication use the local day, not the UTC day. A repeated hour at the end of daylight saving time does not create a second claim. |
| Read-only preview | `due` neither changes the bytes of an existing database nor creates a missing database. |
| Concurrent `tick` calls | Multiple processes prepare at most one reminder per task ID, occurrence, local date and slot. |
| `complete` racing with `tick` | Completion persists. One message prepared before `complete` was serialized is permissible; later `tick` calls must be silent for that occurrence, including the next day. |
| Idempotence | Retrying `complete` for the same occurrence does not record a second completion or close a different occurrence. |
| Snooze | Only the specified current occurrence is deferred; the series schedule does not change. |
| Transaction failure | No partially written occurrences or claims remain. The command exits nonzero; the next valid attempt works. |
| Untrusted text | SQL or shell syntax in titles and notes is stored as data, never executed. |
| Trello import | The source URL and notes are stored locally. Creating the task does not modify the source card. |
| Localized reminder body | Test fresh English defaults and a profile with saved `reminder_heading` and `completion_label`. Only the labels change: titles, short IDs and inline commands stay literal. Check that the formatter adds exactly one `: ` after a colon-free label. |

After a `complete`/`tick` race, inspect `history` for the stored `completed` occurrence and claim count, and check that it produces no further reminders. Requiring silence regardless of which transaction ran first would incorrectly reject a message prepared before completion. A later *new* occurrence is a separate obligation.

## Test the wrapper and the actual no-agent runner

When switching the skill directory to a trusted source checkout, keep the previous directory, wrapper and manifest for rollback. Exercise `install`, `check`, `repair` and normal execution in a temporary profile with a symlink at the **skill root**. On the live profile, intercept the engine invocation without executing it to verify the selected engine and `--db` argument; do not run `tick` on production data as a test. Separately verify that a fresh Hermes process reads the skill instructions through the link and that the job schedule and delivery channel have not changed.

- Run `scripts/cron_layout.py check`. The profile's `scripts/local-personal-tasks/cron/` must contain only the regular wrapper file; there should be no engine copy or link back from the package. In a temporary profile, repeat `install`, remove only the wrapper and confirm that `check` fails, `repair` restores it and `check` passes again.
- Change only the disposable skill's engine; the wrapper should pick up the new behavior without reinstallation. A missing engine must fail without using a fallback or creating a database. Invoke the wrapper with `HERMES_HOME` pointing at a different disposable profile: it must still read the database belonging to its **own** profile and create no files in the other one.
- Before migrating the old layout, retain verified copies of the package and wrapper installation directory. Check the manifest to establish ownership of the old engine copy and verify the old link's target before removing either. The job's script path stays the same during this migration.
- Using a temporary database with a due sample task, call the actual script runner with the configured script path. The first run should output the reminder; a second run in the same slot should be silent. Capture stdout without sending a test message. Verify empty stdout when nothing is due, forwarding of nonempty output, and propagation of stderr and nonzero exit codes on failure.
- To inspect `sys.argv` inside `runpy.run_path`, capture it in a mock `side_effect` **during engine dispatch**. On return, `runpy` restores `argv[0]`.
- `runpy.run_path` on a script file does not itself put the script's directory on `sys.path`. A self-contained standard-library engine does not need this. If the engine is split into sibling modules, verify real imports as well as mocked dispatch.
- Name tests for what they establish: mocked dispatch with empty stdout does not prove that the engine makes no network or model calls. Running a real wrapper on an empty registry verifies execution and silence, not delivery of a nonempty Telegram message. A configured route is not proof of receipt. Test external delivery separately and only with an explicitly agreed test message.

## What a reminder claim guarantees

A claim is committed in the database **before** the reminder is printed to stdout. This deduplicates message preparation; it is not a Telegram acknowledgment. A failure between commit and delivery can leave the user without a message for that day's slot. Do not promise exactly-once delivery or reset completion history to force a resend. Delivery never marks a task complete.

## Before reporting a change as finished

- Run the CLI and all relevant tests against isolated test databases. Confirm the README matches the commands and limitations; passing tests do not replace documentation or initial database setup.
- Verify production data remains intact, ordinary jobs and routes are preserved, and the registry job has not been duplicated.
- If independent reviews were requested, check that each result has returned and covers the current source revision. Compare hashes and reproduce material findings safely. Dispatching a reviewer is not a completed review; do not count an unfinished optional review as passed.
- Report the release outcome once, after required checks. Internal callbacks are not a reason to send repeated “ready” messages.
