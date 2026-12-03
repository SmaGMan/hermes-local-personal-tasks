# Personal Task Tracker

A skill for tracking your personal tasks and reminding you when they’re due. Tell your agent what you need to do, whether it’s a one-time errand or a recurring chore. You do the task; the agent keeps track of what’s still open.

Your tasks and completion history are stored locally in a SQLite database. You don’t need an external task service. Scheduled reminders are optional: once configured, they run without AI and go to the delivery channel you choose.

## Install the skill

You need Hermes, Python 3.11 or later with `sqlite3` and `zoneinfo`, and IANA time zone data. The commands below use a POSIX shell. Use the same Hermes profile for installation and setup.

**From GitHub:**

```sh
hermes skills install SmaGMan/hermes-local-personal-tasks/skills/local-personal-tasks --category productivity
```

Use the `productivity` category: that is where the reminder wrapper looks for the engine. Installing the files does not create a cron job or start delivery.

**From a local checkout, without GitHub:** run this from the repository root for a new installation. If the destination already exists, the copy will not start.

```sh
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
SKILL="$HERMES_HOME/skills/productivity/local-personal-tasks"
mkdir -p "$HERMES_HOME/skills/productivity" &&
  mkdir "$SKILL" && cp -R skills/local-personal-tasks/. "$SKILL/"
```

**For development, instead of copying:** the skill directory itself may be a symlink to a trusted source directory. Run this from the repository root only if the installation path is free:

```sh
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
SKILL="$HERMES_HOME/skills/productivity/local-personal-tasks"
mkdir -p "$HERMES_HOME/skills/productivity" &&
  test ! -e "$SKILL" && test ! -L "$SKILL" &&
  ln -s "$(pwd -P)/skills/local-personal-tasks" "$SKILL"
```

Do not overwrite an existing directory. If switching from an installed copy, keep it for rollback and switch between reminder runs. Then run `install` and `check` as described in the [setup guide](skills/local-personal-tasks/references/setup.md). The next run uses the current source files, so link only to a directory whose edits you trust. The database stays in the profile.

## Track your tasks

After installing from any source:

```sh
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
SKILL="$HERMES_HOME/skills/productivity/local-personal-tasks"
python3 "$SKILL/scripts/task_registry.py" init     # For a new database
python3 "$SKILL/scripts/task_registry.py" defaults
```

For example, ask your agent: “Remind me every Friday at 10:00 UTC to water the plants.” When you’ve watered them, reply with the command from the reminder, such as `complete 001`. That marks this occurrence as done without stopping the weekly reminders. To stop the whole series, use `stop 001`.

For a read-only preview, use `due`, not `tick`: `tick` records a claim for the reminder it prepares.

Hermes explains actions and errors in your preferred language, or in the conversation language if you have not specified one. Task titles and notes are stored as you wrote them. Scheduled reminders are text, not file-sharing instructions: line breaks become spaces, and some punctuation in titles and labels is shown differently so a file reference cannot request an attachment. Use `show 001` to see the original title. Commands and IDs stay literal.

**Reminder language is a separate choice.** A scheduled reminder uses two stored profile labels, not the language of your last chat. If you want localized reminders, choose the wording once during setup or ask Hermes to change it later. For example, to select English wording explicitly:

```sh
python3 "$SKILL/scripts/task_registry.py" defaults --reminder-heading 'Personal task reminders' --completion-label 'Complete'
python3 "$SKILL/scripts/task_registry.py" defaults
```

Check `reminder_heading` and `completion_label` in the output. Enter the labels as plain text: use `Complete`, not `Complete:`. The formatter adds the colon and space before the literal command, producing “Complete: `complete 001`”. Changing chat language does not change these settings or translate your tasks.

To enable delivery, choose the time zone, reminder times and delivery channel separately. The [setup and maintenance guide](skills/local-personal-tasks/references/setup.md) covers installing and checking the wrapper, creating **one** script-only cron job, and updating or removing the skill without losing the database. Tasks and history live outside the skill at `$HERMES_HOME/local-personal-tasks/tasks.sqlite3`. On creation, the data directory is private (0700) and the database file is owner read/write (0600), independent of the process umask; permissions of an existing installation are never changed.

## Repository layout and tests

- [`skills/local-personal-tasks/`](skills/local-personal-tasks/SKILL.md) is the installable package: agent instructions, Python scripts, the cron wrapper template and reference guides.
- `tests/` contains the developer tests and a legacy engine fixture. It is not installed with the skill or required for daily use.
- Author: Vitalii Terekhov. License: [MIT](LICENSE).

Run the tests from the repository root. They use temporary databases and do not send Telegram messages:

```sh
python3 -B -m unittest discover -s tests -p 'test*.py' -v
```

Set `REQUIRE_HERMES_TESTS=1` when testing a release in the Hermes Python environment. This makes the installed cron media-parser regression mandatory; a standalone Python installation otherwise skips just that check.

## How this skill was developed

An AI agent developed Personal Task Tracker following instructions from the project’s author, Vitalii Terekhov. The agent generated all of the project’s code and documentation, including the bundled scripts and this README.
