# Harvest Desk (E*TRADE edition)

A WITI options scanner for Option Harvest members who trade at E*TRADE.

- **Morning scan** (weekdays 6:45 AM Pacific, on GitHub): finds WITI zones on your Option Harvest watchlist
  and prices Great Harvest, Double Harvest and Structured Note setups against the cheat-sheet rules
  (`config.toml`), then posts the best ones to Discord.
- **App** (a private Claude page, phone and computer): Trade Finder, WITI Zones charts, your OH watchlist,
  your E*TRADE positions with 21-day to-dos, and a Discord preview.
- **Read-only**: nothing here can place, change or cancel a trade.

Data: E*TRADE's API (quotes, option chains with Greeks, balances; approved once a day) and Alpaca's free
market data (weekly price history, which E*TRADE's API doesn't have).

**Start here: the step-by-step [setup guide](https://claude.ai/artifact/NMsTDiGpjyrMB9ftFZ6HdS)** (checkboxes, every click explained). Short version: [SETUP.md](SETUP.md).

You need a paid Claude plan (Pro or Max): Claude builds your app and runs its buttons.

The scan rules are in `config.toml`; change them there and the next scan uses them. The rules and WITI method
come from Option Harvest's materials: use them under your own Option Harvest membership.
