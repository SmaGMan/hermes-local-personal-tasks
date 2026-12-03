# Staging semantic migrations: vertical TDD

## Repeatable method
1. Read the staged engine, tests and supplied acceptance specification. Recover missing requirements from authoritative context; do not invent semantics from a directory name or encode guesses as the contract.
2. Respect an engine/tests-only boundary: do not edit production, its DB, cron, docs or skills during the implementation. A later explicit skill-maintenance request is a separate authorization.
3. Pass the staged engine explicitly to every subprocess suite; shared helpers must honor the same `TASK_REGISTRY_SCRIPT` override. Always pass a temporary `--db`; never rely on the engine's default DB. Keep independent acceptance tests unchanged.
4. Run one behavioral tracer bullet RED → minimal engine change → GREEN → regression suite. Repeat. A test passing on first execution is useful characterization, not a demonstrated RED; do not change correct expectations merely to manufacture failure.
5. When old assertions specify deliberately retired backlog behavior, update only those assertions against the approved contract. Retain month-end alignment, DST, source metadata, migration, snooze, completion, claims and concurrent-process checks.
6. Deliver real engine/tests paths, the exact rerunnable command and actual test output. Separate implementation tests from independent acceptance results; do not imply an unrun suite passed.

## High-value SQLite recurrence probes
- Read-only `due` and mutating `tick` must share occurrence selection, including virtual, persisted and migrated rows; preserve snooze metadata in virtual projections.
- Verify preview and rejected mutations leave DB bytes unchanged. Exercise a pre-migration schema before running `init`, not only an already-migrated fixture.
- Legacy backlog: retain the earliest open obligation, mark excess pending rows explicitly, preserve claims/completed timestamps and record an idempotent migration event. Check future-dated legacy rows too.
- Calendar recurrence: first aligned original date strictly after local completion date, not completion plus interval. Include completion before reminder time, same-day retry, leap/month-end and year boundaries.
- A suppressed future legacy row must not make the engine skip the next valid original date or let a later dormant row displace it. Whether a superseded row may be reactivated when its date becomes the legitimate next occurrence must be explicit in the contract; do not present this design choice as universal.
- Terminal stop: repeated stop, resume rejection, no new materialization, no later reminder, and unchanged occurrence/claim history on later ticks. Stopping an unmaterialized task must not create an obligation just to stop it.
- Concurrent real subprocesses: one claim/output per task/date/slot; completion must not duplicate events. A claim before delivery is still not a delivery ACK.
