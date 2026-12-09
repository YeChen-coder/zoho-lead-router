# How the demo video was made

`demo.mp4` (75 seconds) was recorded on 2026-12-08 from the live Zoho Cliq bot,
running against a free Zoho CRM account in the Canada data centre.

| # | Scene | What is shown |
|---|-------|---------------|
| 1 | Opening | Title card with the flow of a request |
| 2 | New record | `Centre In The Square` sent in Cliq. Reply: [NEW]. Then the new account and its research note |
| 3 | Update | `Bingemans` sent in Cliq (the account existed with only a salesperson's note). Reply: [UPDATED]. Then the account: contact details filled, the note kept |
| 4 | Needs review | `Cambridge Memorial Hospital Foundation` sent in Cliq. Reply: [NEEDS REVIEW]. Then the review task |
| 5 | Close | Summary of retries, run IDs and the failed list |

Notes:

- The waits for the bot's reply are sped up 3 times. Real runs took about 8 to
  10 seconds each.
- The Zoho CRM web pages returned server errors while the video was recorded, so
  the CRM screens are cards drawn from the same records read back through the
  CRM API right after each run. They are labelled that way in the video.
- The narration is a synthetic voice.
- The existing accounts were created with `tools/seed_demo.py`.
