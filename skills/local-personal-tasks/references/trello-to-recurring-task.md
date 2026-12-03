# Replace a Trello card with a recurring personal task

1. Read the source card. Preserve the exact account or item it refers to, the source URL, and relevant notes. Creating a reminder is not permission to do the underlying work, such as cleaning out a mailbox.
2. Check the current CLI help, `list` and `defaults`, and rule out an existing active duplicate. If a weekly schedule is missing only the weekday, ask just for the weekday. When using `clarify`, put the options in `choices`, not in the question text. Use explicit time zone and reminder times when given; otherwise use the effective defaults. Do not guess.
3. Create the requested series with an explicit `--start` and the requested recurrence anchor. Read it back with `show TASK_ID`. Verify the title, ID, `kind`, applicable recurrence fields (`weekly_day` or `every_days`), `start`, `timezone`, `reminder_times`, active state, notes and `source_url` against the request.
4. Archive the Trello card **only if the user requested its removal and the new series has been verified in the tracker**. A request to replace the card and remove it already covers archival; do not ask twice. In a board review, “remove” means archive, not delete. Read the card back and verify `closed` is true. If creation or verification fails, or the user asked only to add a personal task, leave the card unchanged.
5. Confirm the actual schedule, first activation date, short task ID and script-only (no-AI) reminder mode. For a transfer, state whether the source card was archived or left in place. Use the user's language for the explanation; keep commands, IDs and user-authored titles and notes literal. Do not print a technical Telegram ID.

## What the wording means

- “Spend an hour” expresses a time budget. Text in a title does not configure a timer, measure elapsed time or complete the task after an hour. Confirm what was actually saved.
- A weekly recurrence date activates an occurrence; it does **not** limit reminders to that weekday. While the current occurrence is open, it is eligible for reminders every day at its configured slots. After completion, the next weekly occurrence falls on the first scheduled weekday strictly after the local completion date. Missed weeks do not create a backlog. More generally, an interval anchored to `--start` is not an interval counted from actual completion.
- “Create a task from this note” does not turn someone else's measurements into the user's results. Preserve attribution for unverified names, versions and observations rather than correcting them by guesswork.
- Use the personal task registry and its shared script-only `tick` for a recurring action the user will perform. Do not create a separate model-driven cron job for each series or set up background Trello sync.
