# Angel Harvest Desk (E*TRADE edition): setup

Angel Harvest Desk scans your Option Harvest watchlist every weekday at 6:45 AM Pacific for WITI zones and
Great Harvest, Double Harvest and Structured Note setups, posts the best ones to your Discord, and shows
everything in a private app on your phone and computer, along with your E*TRADE positions and their 21-day
to-dos.

It only **reads**: it can't place, change or cancel a trade.

Plan on about an hour, plus a few days' wait for E*TRADE's production key (part 1). You need:
an E*TRADE account, a free Alpaca account, a free GitHub account, a Discord server you can post to,
and a paid Claude plan (Pro or Max).

Never paste a key, secret or code into a chat (including with Claude). Keys go only into GitHub's
**Secrets** page, as described below.

---

## Part 1: E*TRADE API keys (start this first: production keys take a few days)

1. On a computer, sign in at **us.etrade.com**.
2. Open the API key page: **https://us.etrade.com/etx/ris/apikey**
   (or search E*TRADE's site for "API key", or start at **developer.etrade.com** → Getting started).
3. Read and accept the agreements E*TRADE shows (the API agreement and the market data agreement:
   choose **non-professional** if you trade for yourself).
4. Request a **sandbox key** first. It comes right away; you don't need to use it, but E*TRADE asks for it
   before a production key.
5. Request a **production key**. Follow E*TRADE's prompts. E*TRADE emails you when it's ready (usually a few
   business days).
6. When it's ready, you'll have two values: a **consumer key** and a **consumer secret**. Keep that page or
   email open: you'll copy them into GitHub in part 4.

Your option level (Level 3) doesn't matter here: Harvest Desk only reads.

## Part 2: Alpaca (free weekly price history for the WITI zones)

E*TRADE's API has no price history, so the scan gets weekly prices from Alpaca's free market data.
No money and no brokerage application are needed.

1. Go to **alpaca.markets** and sign up with your email (choose the free / paper trading option).
2. In the Alpaca dashboard, make sure you're on **Paper Trading**.
3. Find **API Keys** (on the dashboard's home page) → **Generate New Keys** (or **Regenerate**).
4. You'll see a **Key** and a **Secret**. The secret is shown only once: keep the page open until part 4.

## Part 3: Discord (where the 6:45 AM results post)

1. In Discord, open your server → **Server Settings** → **Integrations** → **Webhooks** → **New Webhook**.
2. Pick the channel for the alerts (for example #trade-alerts) and name it **Angel Harvest Alerts**.
3. Click **Copy Webhook URL**. Keep it for part 4.

## Part 4: Your own copy on GitHub

1. Sign in to **github.com** (create a free account if you don't have one).
2. Open the Harvest Desk link your friend shared and click **Use this template** → **Create a new
   repository**.
3. Name it **harvest-desk**, choose **Private**, and click **Create repository**.
4. In your new repository: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
   Add these five, one at a time (Name exactly as written; Secret = the value):

   | Name | Value |
   |---|---|
   | `ETRADE_KEY` | E*TRADE consumer key (part 1) |
   | `ETRADE_SECRET` | E*TRADE consumer secret (part 1) |
   | `ALPACA_KEY_ID` | Alpaca Key (part 2) |
   | `ALPACA_SECRET_KEY` | Alpaca Secret (part 2) |
   | `DISCORD_WEBHOOK_URL` | Discord webhook URL (part 3) |

5. Still in your repository: **Settings** → **Actions** → **General** → under **Workflow permissions**,
   choose **Read and write permissions** → **Save**. (The scan saves its results in your repository.)

GitHub never shows secret values again, which is normal.

## Part 5: Your app (Claude sets it up for you)

1. Go to **claude.ai/code** and connect GitHub if it asks.
2. Start a new session with your **harvest-desk** repository selected.
3. Type: **Read CLAUDE_SETUP.md and set up Harvest Desk for me.**
4. Claude publishes your private app page, creates the scheduled tasks that power its buttons, and gives you
   the link. Click **Allow** whenever Claude asks.
5. Open the link on your phone (Chrome or the Claude app) and on your computer. On a computer you can
   install it as an app with the **Install as app** button at the top.

## Part 6: First run

1. In the app, open **OH Watchlist** → **Add your OH watchlist**. On optionharvest.io open Alpha Report →
   Watchlist, select the table, copy it, paste it into the box, and tap **Save for the morning scan**.
2. Open **My Positions** → **Approve E*TRADE**. In about a minute a link appears: open it, sign in to E*TRADE,
   approve, type the short code E*TRADE shows into the box, and tap **Send code**. Your positions appear.
3. Tap **Scan now** (top right). The first scan takes 20–40 minutes; the results appear in the app.

## Every weekday

- **Before 6:45 AM Pacific** (any time after 9 PM Pacific the night before): **My Positions** →
  **Approve E*TRADE** → link → code → **Send code**. E*TRADE's access ends at midnight Eastern, so this is
  needed once a day.
- At **6:45 AM** the scan runs and posts to Discord. If you forgot to approve, Discord tells you: approve,
  then tap **Scan now**.
- About **7:25 AM** the app shows the new scan.

## If something goes wrong

- **"E*TRADE isn't set up in the cloud yet"**: a secret name in part 4 is misspelled, or missing.
- **"Alpaca didn't accept…"**: re-copy the Alpaca key and secret into the two `ALPACA_` secrets.
- **No Discord post**: check the `DISCORD_WEBHOOK_URL` secret.
- Anything else: open a Claude Code session on your repository and describe what you see.
