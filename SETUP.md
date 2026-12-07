# Harvest Desk: setup

Every weekday at 6:45 AM Pacific this scans your Option Harvest watchlist, posts the best setups to Discord,
and shows everything, plus your E*TRADE positions, in a private app on your phone and computer.

- It only **reads**. It can never place, change or cancel a trade.
- Never paste a key, secret or code into a chat, not even with Claude. Keys go only into GitHub's Secrets page.

The easiest way to follow along is the step-by-step guide page, with checkboxes and Copy buttons:
https://claude.ai/artifact/NMsTDiGpjyrMB9ftFZ6HdS. This is the same thing in short. Use a computer for steps 1 to 5.

## 1. E*TRADE key (start today: it takes a few days)
Sign in at us.etrade.com → open https://us.etrade.com/etx/ris/apikey (or developer.etrade.com → Getting
Started) → accept the agreements (**Non-Professional**) → request a **Sandbox** key → request a
**Production** key. E*TRADE emails a **Consumer Key** and **Consumer Secret**.

## 2. Alpaca (free weekly prices)
alpaca.markets → Sign Up (free **Paper Trading**) → home page **API Keys** → **Generate New Keys**.
Keep the **Key** and **Secret** tab open (the secret shows once).

## 3. Discord
Right-click your server → **Server Settings** → **Integrations** → **Webhooks** → **New Webhook** → name it
**Harvest Alerts**, pick the channel → **Copy Webhook URL** → **Save Changes**.

## 4. GitHub
1. Create a free account at github.com.
2. At the top of this repository's page on GitHub → **Use this template** → **Create a new repository** → name **harvest-desk**,
   **Private** → **Create repository**.
3. **Settings** → **Secrets and variables** → **Actions** → **New repository secret**, five times:

   | Name | Value |
   |---|---|
   | `ETRADE_KEY` | E*TRADE Consumer Key |
   | `ETRADE_SECRET` | E*TRADE Consumer Secret |
   | `ALPACA_KEY_ID` | Alpaca Key |
   | `ALPACA_SECRET_KEY` | Alpaca Secret |
   | `DISCORD_WEBHOOK_URL` | Discord webhook URL |

4. **Settings** → **Actions** → **General** → **Workflow permissions** → **Read and write permissions** → **Save**.

## 5. Claude builds your app
claude.ai/code → connect GitHub if asked → pick **harvest-desk** → type
**Read CLAUDE_SETUP.md and set up Harvest Desk for me.** → answer its two questions → click **Allow** when asked.
The link it gives you is your app.

## 6. First run
1. **OH Watchlist** → **Add your OH watchlist** → paste the table copied from optionharvest.io (Alpha Report →
   Watchlist) → **Save for the morning scan**.
2. **My Positions** → **Approve E*TRADE** → open the link → sign in, Accept → type the code into the app's box →
   **Send code**.
3. **Scan now**. Results arrive in 20 to 40 minutes.

## 7. Phone
Open the app link on your phone → iPhone Safari: Share → **Add to Home Screen**; Android Chrome: ⋮ →
**Add to Home screen**.

## Every weekday
- After 9 PM Pacific and before 6:45 AM: **My Positions** → **Approve E*TRADE** → link → code → **Send code**.
- 6:45 AM: scan runs and posts to Discord. Forgot to approve? Discord tells you: approve, then **Scan now**.
- About 7:25 AM: the app shows the new results.

## If something goes wrong
- **"E*TRADE isn't set up in the cloud yet"**: a secret name in step 4 is misspelled or missing.
- **"Alpaca didn't accept…"**: re-copy the Alpaca key and secret into the two `ALPACA_` secrets.
- **No Discord post**: check the `DISCORD_WEBHOOK_URL` secret.
- Anything else: open claude.ai/code on your repository and describe what you see.
