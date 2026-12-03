# What a delivered reminder looks like

Three components determine what the user sees:

1. The registry renders the **reminder body** from the profile's `reminder_heading` and `completion_label`, the task title, the short numeric ID and a copyable command such as `complete 001`. It treats all three user-supplied fields as display text, including values saved before an upgrade. It flattens line breaks and controls and substitutes visible punctuation in attachment directives, image markup and backticks. Ordinary wording such as `A/B [draft]`, bare file paths and normal URLs are unchanged. For example, `MEDIA: draft` is shown as `MEDIA∶ draft`. This protects the skill’s output before the shared Hermes media parser runs; it does not turn off that parser for other jobs. The label separator is rendered with the label so it cannot form part of a directive. The command comes only from the tracker. `show`, `due`, and `defaults` retain the original values; no migration is needed.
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
- Use a descriptive reminder heading. Avoid Hermes silence markers such as `SILENT` or `[SILENT]`: cron can suppress a message based on its first line, independently of attachment handling.
- Verify final formatting with a captured payload and a stubbed send. With the installed Hermes runtime, check that its actual cron media extractor recognizes a synthetic attachment directive on its own but returns no attachments and the exact expected text for the rendered reminder. Do not run `tick` on the live database or send an unsolicited Telegram test message.
