# n8n workflows

n8n schedules and delivers; all the reasoning stays in the FinScout service.

| File | What it does |
|---|---|
| `workflows/a-weekday-digest.json` | Weekdays at 08:00 Europe/Sofia: researches the watchlist, sends a Telegram digest, logs one row per ticker to a Google Sheet |
| `workflows/b-on-demand.json` | Send the bot a ticker (`AAPL` or `/research AAPL`) and it replies with the full thesis |

Both call `/health` first. If the service does not answer, you get a "FinScout offline" message instead.

- **Digest (A):** per ticker, the status, confidence, thesis headline, top risk and a link to the latest SEC filing.
- **Reply (B):** the status, confidence and headline, then every section (what the company does, recent trend,
  bull case, bear case, key risks, valuation) and the filing link. A long thesis arrives as several messages.

If claims were removed or disputed, the reply (B) ends with a short **Issues** list saying in which section and
why. Coverage gaps are not listed there.

Neither includes the Evidence appendix. It and the detailed issues are in the full report
(`GET /research/{run_id}`, which needs the API key).

## Setup

You need the service running (`uv run python -m app.api`), an HTTPS tunnel to it, a Telegram bot and, for
workflow A, a Google Sheet.

The service listens on 127.0.0.1 only; keep it that way. The tunnel (the plan is Tailscale Funnel) runs on the
same PC and forwards to `http://127.0.0.1:8000`.

1. **Telegram:** create a bot with @BotFather and note its token. Send the bot a message, then open
   `https://api.telegram.org/bot<token>/getUpdates` and note `chat.id`.
2. **Google Sheet:** add a tab named `Runs` with this first row:

       date	ticker	status	confidence	headline	top_risk	link	run_id	error

3. **Credentials in n8n:**

   | Name | Type | Value |
   |---|---|---|
   | FinScout API key | Header Auth | Name `X-API-Key`, value = `API_KEY` from `.env` |
   | FinScout Telegram bot | Telegram API | the bot token |
   | FinScout Google Sheets | Google Sheets OAuth2 | your Google account |

4. **Import** both files (workflow menu → Import from File). In each node that shows a credential warning,
   pick the credential from the table.
5. **Fill in the Config node** of each workflow:

   | Setting | Value |
   |---|---|
   | `baseUrl` | the tunnel's HTTPS address, without a trailing slash |
   | `chatId` | your chat ID. Workflow B ignores every other chat |
   | `sheetId` | the ID from the sheet's URL (A only) |
   | `watchlist` | tickers separated by commas (A only) |
   | `pollSeconds`, `maxAttempts` | how often to ask for the result, and how many times before giving up (A: 30 s × 60, B: 15 s × 80) |

6. Run each once by hand, then **activate** them.

To test the offline message, stop the service and run workflow A.

## Cost

Each new report costs OpenAI credit (about $0.03, or $0.09 with a revision). A three-ticker watchlist on every
weekday is roughly $2–6 a month. Asking again for a ticker on the same day reuses the report.

## Changing the workflows

The JSON is generated. Edit `lib/` (the code in the Code nodes) or `build.js` (nodes and wiring), then:

    node n8n/build.js
    uv run pytest

Import the new file into n8n again, and re-enter the Config values and credentials. Changes made in the n8n
editor are lost at the next import unless you copy them back here.

| File | Contents |
|---|---|
| `lib/poll.js` | what each status answer means, and the cap on attempts |
| `lib/digest.js` | the Telegram messages (digest and full thesis) and sheet rows |
| `lib/tickers.js` | reading the watchlist and incoming messages |
