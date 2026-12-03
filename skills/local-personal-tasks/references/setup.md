# Set up the installed skill

These commands assume a POSIX shell and an installed copy of the skill. The reminder wrapper expects the `productivity` category. Select the intended profile before continuing:

```sh
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
SKILL="$HERMES_HOME/skills/productivity/local-personal-tasks"
python3 "$SKILL/scripts/task_registry.py" --help
```

The database lives **outside the skill**, at `$HERMES_HOME/local-personal-tasks/tasks.sqlite3`. On a fresh installation, run `python3 "$SKILL/scripts/task_registry.py" init`. Do not recreate an existing registry when upgrading. A new data directory is created private (0700) and a new database file owner read/write (0600), whatever the process umask is; the engine never changes permissions of an existing directory or database, so deliberate shared access stays as configured. A new registry defaults to 09:00 UTC and has no delivery destination. Use `defaults` to inspect the effective settings; changing them is optional. For example, `defaults --timezone Asia/Tokyo --reminder-times 09:00,18:00` sets schedule defaults for **future tasks**. To override them for one task, pass the time zone and reminder times when creating it.

## Choose the reminder wording

The fresh-profile heading is `Personal task reminders` and the completion label is `Complete`. For reminders in another language, agree on the two strings with the user and save them once in the profile. For example, to select the English wording explicitly:

```sh
python3 "$SKILL/scripts/task_registry.py" defaults --reminder-heading 'Personal task reminders' --completion-label 'Complete'
python3 "$SKILL/scripts/task_registry.py" defaults
```

Check `reminder_heading` and `completion_label` in the returned JSON. Store the label **without a trailing colon**: the formatter adds `: ` before the inline command. These are rendering settings for the profile, not schedule defaults copied into a task. The unattended job uses the saved wording; it does not detect the chat language or call a model. In conversation, explain results and errors and confirm actions in the user's preferred language (otherwise the conversation language). Keep commands, flags, IDs, paths and user-authored titles and notes unchanged.

## Connect cron after installation

You can use `scripts/task_registry.py` before connecting cron. `$SKILL` may be a regular directory or a symlink to a trusted source directory. Do not symlink the parent `skills/` or `productivity/` directories, or redirect `scripts/`, the engine, or the path to the wrapper template inside the package. The deployed wrapper must be a regular file. A broken link must fail, not start a fallback engine. Keep the database in the profile that owns the wrapper, never in the checkout.

1. Install and check the wrapper. Neither command runs `tick`, creates a job or sends a message:

   ```sh
   python3 "$SKILL/scripts/cron_layout.py" install
   python3 "$SKILL/scripts/cron_layout.py" check
   ```

   Expected layout:

   ```text
   $HERMES_HOME/scripts/local-personal-tasks/cron/local_task_reminders.py  # only file cron runs
   $HERMES_HOME/scripts/local-personal-tasks/.installed-sha256.json       # wrapper checksum manifest
   $SKILL/assets/cron/local_task_reminders.py                             # template for install and repair
   $SKILL/scripts/task_registry.py                                        # engine shared by the CLI and cron
   $SKILL/scripts/cron_layout.py                                          # install, check and repair
   $HERMES_HOME/local-personal-tasks/tasks.sqlite3                         # profile data and history
   ```

   Cron runs the wrapper, which passes `tick` and the explicit path to its own profile's database to the shared engine. Do not copy the engine into the cron directory or create a `$SKILL/scripts/cron` link. If the engine is removed or moved, the job fails rather than using an old copy or another profile's database.

2. Inspect `hermes cron list` first. Reuse the existing script-only job: **keep its ID, schedule and delivery channel**. If it already runs the right script without an agent, leave it alone. To update the entry point:

   ```sh
   hermes cron edit JOB_ID --script local-personal-tasks/cron/local_task_reminders.py --no-agent
   ```

   For a new installation, select the delivery channel in cron, not in the task or the script. This example polls every five minutes; replace `DESTINATION` with the intended destination:

   ```sh
   hermes cron create '*/5 * * * *' --name local-personal-task-reminders --script local-personal-tasks/cron/local_task_reminders.py --no-agent --deliver 'DESTINATION'
   ```

   The polling interval does not replace a task's reminder times. Empty stdout means there is no reminder to deliver. Do not trigger the production job just to test setup, print the delivery address in confirmations, or promise delivery before the job is configured.

## Maintenance, upgrades and removal

- `check` is read-only. It checks paths, source availability, Python syntax, the deployed wrapper and its checksum. It does not verify delivery.
- `repair` restores a missing wrapper from `assets/cron/`; it does not overwrite a manually edited file. If the engine itself is missing, restore the skill at the expected path first.
- If only the engine changes, the next run uses it without reinstalling the wrapper. If the wrapper template changes, run `install`, then `check`.
- To migrate from the old two-file layout with a link back to the cron directory, run `install`. It checks the old installation, replaces the wrapper, removes only the managed engine copy and its verified directory link, then updates the checksum manifest. It stops on a conflicting file or link. If the job already uses the same script path, its configuration does not need to change.
- When uninstalling, disable the corresponding job first. You can then remove its installation directory (`$HERMES_HOME/scripts/local-personal-tasks/`) and the skill. Keep the database if you need the tasks or their history.
