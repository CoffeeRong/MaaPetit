# Notifications and Troubleshooting

On desktop, open **Settings → Notifications & Connections → Notifications**. For failure alerts only, connect one channel and select only the failure outcome. Check chopping progress, fishing alerts and subscriptions separately.

## Send yourself a test

1. Choose a channel below. Adding a QQ Bot or Custom Webhook turns on **Enable external notifications**, which is off by default. Existing channels may resume sending.
2. Click **Send test** and check the recipient app. You can test a usable channel with the master switch or its **Automatic** switch off. The report preview only shows samples.
3. Enable both switches and check the automatic recipient list, even for a linked WeChat account. This list checks local configuration only. It cannot verify connectivity.

| Channel | Setup and checks |
| --- | --- |
| QQ Bot | Scan with the receiving QQ account and add the bot as a friend. Use a dedicated bot to avoid disconnecting another app. Experimental Markdown tests use a fixed sample. Try plain text first. |
| WeChat ClawBot | Consent to verification, scan and send the code to the bot within five minutes. Keep the panel open until confirmed. Scanning may affect existing connections. Link again if authorization expires. |
| Custom Webhook | Enter a URL accepting JSON POST requests. Put each header on its own line as `Name: Value`. For a receiver expecting a text field, try `{"text":"{title} {content} {time}"}`. Keep placeholders inside JSON string values. Omitting `{content}` drops the message body. Upgrades remove legacy GET URLs. |

## Choose when to receive alerts

- **Run reports**. Choose completion with no recorded failures, a failed task or scheduled start, and manual stop separately. If an earlier task failed, check the failure option. Resident Assist itself sends no run report. Windows users can enable hourly Star Orders reminders separately.
- **Interval notifications**. Under Fishing, use the task number to open the advanced options for the matching Coastal Patrol, Pond or Galactic Bazaar Bridge task. Only time running that task counts. A shorter run produces no progress alert. Progress covers the current session. Run totals include only sessions linked to that run. Turning off fishing statistics keeps the main report.
- **[Auto Tree Chopping](features/tree-chopping.md)**. Enable interval notifications in each task's advanced options (off by default, 30 minutes when enabled, range 1–9999). Changing the interval restarts the timer but keeps cumulative counts. Time includes waiting. Blind chopping counts action points, so it cannot tell you how much wood you earned. Fishing statistics do not affect these alerts.
- **Special catch alerts**. Coastal Patrol and Pond send an immediate alert for a confirmed Radiant catch by default. Disabling this leaves screenshots, window effects and interval timing unchanged. See [Fishing](features/fishing.md).
- **No-catch alerts** are off by default. Enable automatic notifications, configure a channel and turn on "Alert after 5 minutes without a catch" under Advanced Options in each task for coastal patrol, pond fishing and bazaar bridge fishing. After 5 active minutes without a catch, each task alerts once at the next patrol or fishing spot check while still running. Pauses do not count. A catch restarts the timer. Changing spots does not. Automatic recovery defers the alert. Stop conditions take priority and the existing run report settings still apply.

## Shopping and price alerts

Open the aggregator from Notifications. Enter an item or choose a favorite and check the reminder time (tomorrow at 09:00 by default). Subscribe to a crop for a new high for that crop, or all crops for a new market-wide high within the current price window.

Keep the desktop client running. Web can show host history and send tests while hiding stored credentials. A browser or headless service alone does not run desktop subscription checks. For partial or unknown results, check the recipient first. The client avoids resending the same shopping reminder or the same price within that window. Recipient changes apply to future events.

## Find missing or duplicate alerts

1. **Tests work but runs seem silent**. Expand automatic notifications in **Delivery history**. Tests appear separately. Each list holds the latest 100 requests since the host started. The legacy **Latest client send** fallback covers only tests and subscription alerts since the client started. It cannot tell you whether the host sent a report.
2. **No matching entry**. Check the outcome, task number and timing, then the automatic recipient list. Locked channels cannot be tested. Try the original OS account and see the [FAQ](faq.md).
3. **A request appears but the phone is silent**. Expand it to check each channel. Acceptance only confirms that the channel took the request. For pending receipts or unconfirmed WeChat messages, check the receiving account and conversation before testing again. Hide URLs, headers, QR codes and accounts in feedback.
4. **Several messages arrived together**. Compare event types and channels. A catch can coincide with progress or completion. Check for channels pointing to the same recipient and for extra System Notification or Webhook actions in the [queue](features/README.md). They run when reached even with external notifications off.

## Allow bot queries or remote control

Open **Settings → Notifications & Connections → Remote Access**. Both permissions default to off. Keep the desktop app running. The standalone `maapetitd` service does not process bot commands.

1. **Check status.** Enable **Bot command queries** and message the bound QQ Bot or WeChat ClawBot privately. Send `/menu` for the command list or `/status` for the current state. The bot ignores ordinary chat. It replies in the app language and accepts command aliases in other supported languages.
2. **Check fishing statistics.** `/fish` covers the current run of the active auto-flow. `/summary` uses the game day starting at 06:00 server time. Both use the notification detail setting. A query captures the account, running auto-flow and game day when sent. If live detection fails, the bot uses a non-default account explicitly selected on the statistics page. If neither is available, it asks for clarification.
3. **Start and stop remotely.** Keep queries enabled and turn on **Allow Bot remote start/stop**. Use `/start [number]` and `/stop`. Remote start uses the same preflight and administrator checks as the desktop **Start** button. After the acknowledgement, wait for the start, failure or timeout message.

If several QQ Bots are enabled, only the first handles commands. Turning off queries disconnects the QQ gateway and pauses WeChat polling. Changing permissions or bindings invalidates pending starts and unsent replies, even if you restore the previous settings.

## Report examples

Both end-of-run reports show the date, start and end times, and outcome. They list up to five failed jobs first, then up to ten successful jobs, with counts for the rest. Positions refer to the queue at submission, as in `#2 Claim Mailbox`. If the built-in name is uncertain, only the position appears.

- **Compact reports** with fishing statistics enabled show catches, catches per hour, times food was eaten, and nonzero counts for radiant, gold and purple fish.
- **Detailed reports** can also show troubleshooting hints, sessions, fishing time, casts, gold borders, new species, escapes, timeouts, verified rare or radiant fish names, and stop reasons. Missing metrics are omitted. Reports indicate which sessions are covered when some records are missing.

Fishing progress is cumulative within the current session. Run time and fishing time appear separately. The [detailed preview](../../images/report-preview-light.png) and [compact preview](../../images/report-preview-dark.png) show progress and a failed run in the default webhook format. Omitting `{content}` from a custom template leaves out the body.

| Only legacy GET configured | Other channels configured |
| --- | --- |
| ![Notifications disabled after removal](../../images/notification-light.png) | ![Custom Webhook and QQ Bot retained](../../images/notification-dark.png) |
