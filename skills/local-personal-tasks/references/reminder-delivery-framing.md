# What a delivered reminder looks like

Three components determine what the user sees:

1. The registry renders the **reminder body**. It uses the profile's `reminder_heading` and `completion_label`, the title as entered, the short numeric ID, and an inline command such as `complete 001`. The formatter adds `: ` after the stored completion label. Changing the label does not translate the command.
2. The script-only runner executes the entry point and captures stdout. This verifies the body, not the final Telegram message.
3. Cron delivery may add a header and footer. The platform adapter then formats the message.

When asked to show a notification, show the full text expected on the configured delivery path, using the active profile's labels and effective framing setting. If only stdout has been checked, identify the example as the **reminder body**, not as the complete message. The unattended job does not infer a language from the chat. See [setup](setup.md) for the one-time label settings.

## Hermes delivery framing

In the inspected version of `cron.scheduler`, the delivery path calls `load_config()` and reads `cron.wrap_response`, falling back to `True`. With wrapping enabled, the example below shows the full text *before platform formatting*, using the default English labels and a sample task title:

```text
Cronjob Response: <job name>
(job_id: <job id>)
-------------

Personal task reminders
• [001] Check the list
  Complete: `complete 001`

To stop or manage this job, send me a new message (e.g. "stop reminder <job name>").
```

The cron header and footer are neither registry stdout nor the runtime metadata footer of an ordinary agent reply. Clean stdout does not imply these lines are absent from delivery. Localizing the two registry labels does not change Hermes's framing or the task title.

## Verification and change boundaries

- Before describing a delivery, inspect the effective setting via `hermes_cli.config.load_config()` and the delivery code in use. Do not rely on a previously recorded value. Consult the current Hermes documentation before changing the configuration.
- In the inspected implementation, `cron.wrap_response: false` disables this framing for **all cron deliveries that use that configuration**, not just one task or one job. Do not promise a per-job switch without checking the installed version.
- A question such as “Will that text still be there?” asks for an explanation; it does not authorize changing the setting or Hermes core. Obtain agreement on the impact on other jobs before disabling framing for the sake of one reminder.
- `stop reminder <job name>` in the English footer manages the **whole cron job**: stopping the shared job stops reminders for every task it serves. In contrast, `stop 001` permanently stops only task 001, and `complete 001` completes only its current occurrence. Keep these commands literal when explaining them in another language.
- Verify final formatting with a captured payload and a stubbed send. Do not run `tick` on the live database or send an unsolicited Telegram test message.
