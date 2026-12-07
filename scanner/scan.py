"""Morning scan: find WITI zones, price the trades, write the report, post to Discord.

    python -m scanner.scan            # live scan (needs TT_SECRET, TT_REFRESH)
    DISCORD_WEBHOOK_URL=... python -m scanner.scan   # also posts the alert
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tomllib
from dataclasses import fields
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import discord
import csv
import re
from contextlib import AsyncExitStack

from .data import DXLinkStreamer, Tasty, open_session
from .trades import Rules, TickerInput, evaluate, note_cap, pick_expiration, pick_note_long, pick_note_mid
from .witi import best_zone, find_zones

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("harvest")


def load_config(path: Path = ROOT / "config.toml") -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def rules_from(cfg: dict) -> Rules:
    names = {f.name for f in fields(Rules)}
    return Rules(**{k: v for k, v in cfg.get("rules", {}).items() if k in names})



def short_error(e: Exception) -> str:
    """One readable line for the report, never a raw web page."""
    import re
    msg = str(e)
    if "429" in msg:
        return "tastytrade was busy, too many requests"
    msg = re.sub(r"<[^>]+>", " ", msg)
    msg = re.sub(r"\s+", " ", msg).strip()
    return msg[:100] + ("…" if len(msg) > 100 else "")



def read_oh_watchlist(path) -> list[str]:
    """Tickers saved from your Option Harvest watchlist by the Harvest Desk Mac app (one per line)."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    out = [x.strip().upper() for x in lines]
    return list(dict.fromkeys(x for x in out if re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", x)))

async def run(cfg: dict) -> dict:
    rules = rules_from(cfg)
    w = cfg.get("witi", {})
    today = date.today()
    provider = cfg.get("data", {}).get("provider", "tastytrade").lower()
    if provider == "etrade":
        from .data_etrade import Etrade, open_etrade
        opener, make = open_etrade, Etrade
    else:
        opener, make = open_session, Tasty
    async with opener() as session:
        tt = make(session)
        source = "config.toml"
        symbols = []
        wf = cfg["scan"].get("watchlist_file")
        if wf and (ROOT / wf).exists():
            with open(ROOT / wf, newline="") as f:
                symbols = list(dict.fromkeys(r["Ticker"].strip().upper() for r in csv.DictReader(f)
                                             if r.get("Ticker", "").strip()))
            source = wf
        if not symbols and cfg["scan"].get("tastytrade_watchlist"):
            symbols = await tt.watchlist(cfg["scan"]["tastytrade_watchlist"])
            source = f"tastytrade watchlist “{cfg['scan']['tastytrade_watchlist']}”"
        if not symbols:
            symbols = [s.upper() for s in cfg["scan"]["watchlist"]]
            source = "config.toml"
        oh_syms = read_oh_watchlist(ROOT / cfg["scan"].get("oh_watchlist_file", "oh_watchlist.txt"))
        if oh_syms:
            new = [x for x in oh_syms if x not in symbols]
            symbols += new
            source += f" + OH watchlist ({len(oh_syms)} tickers, {len(new)} not already on it)"
        log.info("Scanning %d tickers from %s", len(symbols), source)
        prices, earnings, acct, candles = await asyncio.gather(
            tt.prices(symbols), tt.earnings(symbols), tt.account(),
            tt.weekly_candles(symbols, w.get("lookback_weeks", 260)))
        portfolio = acct.net_liq or cfg["account"]["portfolio_value"]
        demo_sizes = [float(x) for x in cfg.get("demo", {}).get("account_sizes", [10_000, 1_000_000])]
        sized: dict[float, list] = {n: [] for n in demo_sizes}
        cards, problems = [], ([tt.watchlist_note] if getattr(tt, "watchlist_note", "") else [])
        zone_charts: dict[str, dict] = {}
        stack = AsyncExitStack()
        greeks_stream = None
        if not getattr(tt, "offline", False) and getattr(tt, "streams", True):
            greeks_stream = await stack.enter_async_context(DXLinkStreamer(session))
        for sym in symbols:
            price = prices.get(sym)
            if not price or not candles.get(sym):
                problems.append(f"{sym}: no price or candles")
                continue
            zones = find_zones(candles[sym], lookback_weeks=w.get("lookback_weeks", 260),
                               departure_body_vs_median=w.get("departure_body_vs_median", 1.5),
                               strong_departure_vs_median=w.get("strong_departure_vs_median", 2.5))
            zone = best_zone(zones, price)
            if zone is None:
                log.info("%s: no valid WITI below $%.2f", sym, price)
                continue
            zone_charts[sym] = zone_chart(candles[sym], zone, zones, price)
            t = TickerInput(sym, price, zone, today, earnings=earnings.get(sym))
            harvest = (price - zone.top) / zone.top * 100 <= rules.price_wait_pct
            try:
                chain = await tt.chain(sym)
                exp = pick_expiration(chain.expirations, rules) if chain else None
                if exp and harvest:
                    t.expiration, t.dte = exp
                    lo = min(zone.bottom, price * 0.80) * 0.95
                    t.rows = await tt.strike_rows(chain.strikes[exp[0]], lo, price * 1.15,
                                                  streamer=greeks_stream)
                # Structured Notes on every zone: the 45–53 day one (already in the rows above when
                # the price is near the zone) and a long one, the first expiration 180+ days out.
                # Structured Notes: ~45 days (in the harvest rows when price is near the zone), ~60 days and 180+ days.
                extra = [pick_note_mid(chain.expirations, rules), pick_note_long(chain.expirations, rules)] if chain else []
                legs = ([] if harvest or not exp else [exp]) + [e for e in extra if e]
                cap = note_cap(price, zone, rules)
                for e_day, e_dte in legs:
                    below = sorted((float(k.strike_price) for k in chain.strikes[e_day] if float(k.strike_price) <= cap), reverse=True)[:4]
                    if len(below) >= 2:
                        # down far enough for a long put note_width_pct under the lowest short-put candidate
                        lo = below[-1] - price * (rules.note_width_pct + 1) / 100
                        rows = await tt.strike_rows(chain.strikes[e_day], lo, below[0], streamer=greeks_stream)
                        t.note_legs.append((e_day, e_dte, rows))
            except Exception as e:
                problems.append(f"{sym}: option chain failed ({short_error(e)})")
                log.exception("%s chain", sym)
            card = evaluate(t, portfolio, rules)
            if card:
                for n in demo_sizes:  # the same setups graded for other account sizes, for the demo
                    other = evaluate(t, n, rules)
                    if other:
                        sized[n].append(other)
                cards.append(card)
                log.info("%s: %s %s score %s", sym, card["status"], card.get("s"), card["score"])
        await stack.aclose()
    cards.sort(key=lambda c: -c["score"])
    for lst in sized.values():
        lst.sort(key=lambda c: -c["score"])
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return {
        "scannedAt": now.isoformat(timespec="minutes"),
        "scannedLabel": f"{now:%-I:%M %p} PT · {now:%a %b %-d}",
        "watched": len(symbols), "watchlistSource": source, "ohWatch": oh_syms, "netLiq": acct.net_liq, "buyingPower": acct.buying_power,
        "portfolio": portfolio, "rules": {f.name: getattr(rules, f.name) for f in fields(Rules)},
        "problems": problems, "trades": cards, "zones": zone_charts,
        "sized": {_size_label(n): {"portfolio": n, "trades": lst} for n, lst in sized.items()},
    }


CHART_WEEKS = 78


def _size_label(n: float) -> str:
    return f"${n / 1e6:g}M" if n >= 1e6 else f"${n / 1e3:g}K"


def _ohlc(c) -> list[float]:
    return [round(c.open, 2), round(c.high, 2), round(c.low, 2), round(c.close, 2)]


def zone_chart(candles, zone, zones, price) -> dict:
    """What the WITI Zones page needs to draw and explain one ticker's zone:
    the base and departure candles, a close-up around them, the last
    CHART_WEEKS weeks, and any other live zones below the price."""
    i = candles.index(zone.base)
    close = candles[max(0, i - 4):i + 6]
    recent = candles[-CHART_WEEKS:]
    others = [z for z in zones if z.valid and z.bottom <= price and z is not zone]
    others.sort(key=lambda z: -z.top)
    return {
        "base": {"day": zone.base.day.isoformat(), "c": _ohlc(zone.base)},
        "dep": {"day": zone.departure.day.isoformat(), "c": _ohlc(zone.departure)},
        "median": round(zone.median_body, 3), "strong": zone.strong_departure,
        "ratio": round(zone.departure.body / zone.median_body, 2) if zone.median_body else None,
        "top": round(zone.top, 2), "bottom": round(zone.bottom, 2), "pa": round(zone.pa_top, 2),
        "tests": [d.isoformat() for d in zone.tests],
        "close": {"start": close[0].day.isoformat(), "c": [_ohlc(c) for c in close]},
        "recent": {"start": recent[0].day.isoformat(), "c": [_ohlc(c) for c in recent]},
        "others": [{"top": round(z.top, 2), "bottom": round(z.bottom, 2), "base": z.base.day.isoformat()}
                   for z in others[:3]],
    }


def write_report(report: dict, out_dir: Path = ROOT / "docs") -> Path:
    """scan.json and zones.json beside the page; the page embeds the scan
    without the chart data and fetches zones.json for the WITI Zones view."""
    out_dir.mkdir(exist_ok=True)
    zones = report.get("zones", {})
    (out_dir / "zones.json").write_text(json.dumps(zones, separators=(",", ":")))
    # the same scan graded for other account sizes, for the view-only demo
    (out_dir / "scan_sizes.json").write_text(json.dumps(report.get("sized") or {}, separators=(",", ":")))
    report = {k: v for k, v in report.items() if k not in ("zones", "sized")}
    (out_dir / "scan.json").write_text(json.dumps(report, indent=1))
    page = (out_dir / "index.html").read_text()
    blob = json.dumps(report).replace("</", "<\\/")
    start = page.index('<script id="scan" type="application/json">')
    end = page.index("</script>", start)
    page = page[:start] + '<script id="scan" type="application/json">' + blob + page[end:]
    (out_dir / "index.html").write_text(page)
    return out_dir / "index.html"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load_config()
    try:
        report = asyncio.run(run(cfg))
    except PermissionError as e:
        # E*TRADE edition: today's E*TRADE approval is missing. Say so in Discord instead of failing quietly.
        log.error("%s", e)
        hook = os.environ.get("DISCORD_WEBHOOK_URL")
        if hook:
            link = os.environ.get("DESK_URL")
            discord.post(hook, {"content": "⏸️ **Morning scan skipped: E*TRADE needs today's approval.** Open Harvest Desk → "
                                           "My Positions → **Approve E*TRADE**, then tap **Scan now**." + (f"\n{link}" if link else "")})
        return 3
    write_report(report)
    log.info("%d cards, %d problems", len(report["trades"]), len(report["problems"]))
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        msg = discord.build_message(report["trades"], report["watched"], report["scannedLabel"],
                                    os.environ.get("DESK_URL") or None)
        discord.post(hook, msg)
        log.info("Posted to Discord")
    return 0


if __name__ == "__main__":
    sys.exit(main())
