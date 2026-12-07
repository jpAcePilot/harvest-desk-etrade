"""Your tastytrade option trades with the 21-day playbook to-dos, read in the cloud (read-only).

Writes positions_out.json: {"at": ISO time, "sections": [{"key", "title", "text", "error"}]} in the same
text format the Harvest Desk page already reads from Jarvis, so the phone can show it with the iMac off.
It never places, changes or cancels anything.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "positions_out.json"
log = logging.getLogger("positions")

OCC = re.compile(r"^([A-Z.]{1,6})\s*(\d{6})([CP])(\d{8})$")
TITLE = "📋 tastytrade positions & to-dos"


@dataclass
class Leg:
    under: str
    exp: date
    right: str          # "P" or "C"
    strike: float
    qty: int            # signed: negative = short
    pnl: float          # dollars, open P&L


@dataclass
class Acct:
    number: str
    nickname: str = ""
    net_liq: float | None = None
    bp: float | None = None
    legs: list[Leg] = field(default_factory=list)
    shares: list[tuple[str, float]] = field(default_factory=list)   # (symbol, open P&L)


def parse_occ(sym: str):
    m = OCC.match(sym.replace(" ", "")) or OCC.match(sym)
    if not m:
        return None
    root, ymd, right, k = m.groups()
    return root, datetime.strptime(ymd, "%y%m%d").date(), right, int(k) / 1000


def _money(x: float) -> str:
    return f"{'+' if x >= 0 else '-'}${abs(x):,.0f}"


def _strike(k: float) -> str:
    return f"{k:g}"


def _day(d: date, today: date) -> str:
    s = f"{d:%a %b} {d.day}"
    return s + (f" '{d:%y}" if d.year != today.year else "")


def label(legs: list[Leg]) -> str:
    sp = [l for l in legs if l.right == "P" and l.qty < 0]
    lp = [l for l in legs if l.right == "P" and l.qty > 0]
    sc = [l for l in legs if l.right == "C" and l.qty < 0]
    lc = [l for l in legs if l.right == "C" and l.qty > 0]
    if sp and sc and lc:
        return "Great Harvest" if min(c.strike for c in sc) <= max(p.strike for p in sp) else "Double Harvest"
    if sp and lp and not sc:
        return "Structured Note"
    if sp and not (sc or lc or lp):
        return "Harvest put"
    if sc and lc and not sp:
        return "Call spread"
    if sp and sc and not lc:
        return "Strangle"
    return "Options"


def trade_block(under: str, legs: list[Leg], today: date, earnings: date | None) -> str:
    lab = label(legs)
    pnl = sum(l.pnl for l in legs)
    lines, todos = [], []
    puts = sorted({l.exp for l in legs if l.right == "P" and l.qty < 0})
    sp = [l for l in legs if l.right == "P" and l.qty < 0]
    for l in sorted(sp, key=lambda l: (l.exp, -l.strike)):
        n = (l.exp - today).days
        q = f"{abs(l.qty)}× " if abs(l.qty) > 1 else ""
        lines.append(f"• {q}Short ${_strike(l.strike)} put · {_day(l.exp, today)} ({n} days)")
    lp = [l for l in legs if l.right == "P" and l.qty > 0]
    for l in sorted(lp, key=lambda l: (l.exp, -l.strike)):
        n = (l.exp - today).days
        lines.append(f"• Long ${_strike(l.strike)} put · {_day(l.exp, today)} ({n} days)")
    first_put = puts[0] if puts else None
    if first_put:
        p21 = first_put - timedelta(days=21)
        left = (p21 - today).days
        if left > 0:
            lines.append(f"• 21-day point: {_day(p21, today)} (in {left} days)")
    calls = [l for l in legs if l.right == "C"]
    for exp in sorted({l.exp for l in calls}):
        cs = sorted(l.strike for l in calls if l.exp == exp and l.qty < 0)
        cl = sorted(l.strike for l in calls if l.exp == exp and l.qty > 0)
        n = (exp - today).days
        if cs and cl:
            lines.append(f"• Call spread {'/'.join(_strike(k) for k in cs + cl)} · {_day(exp, today)} ({n} days)")
        else:
            for k in cs:
                lines.append(f"• Short ${_strike(k)} call · {_day(exp, today)} ({n} days)")
            for k in cl:
                lines.append(f"• Long ${_strike(k)} call · {_day(exp, today)} ({n} days)")
    flag = ""
    if first_put and (first_put - today).days <= 21:
        todos.append("At/under 21 days — playbook: roll only the put" if calls else "At/under 21 days — playbook: roll or close the put")
        flag = "🔴 "
    last = max(l.exp for l in legs)
    if earnings and today <= earnings <= last:
        todos.append(f"Earnings {_day(earnings, today)} — before this trade expires")
        flag = flag or "🟡 "
    out = [f"{flag}**{under} · {lab}** · P&L {_money(pnl)}"] + lines + [f"→ {t}" for t in todos]
    return "\n".join(out)


def build_text(accts: list[Acct], today: date, earnings: dict[str, date]) -> str:
    parts = []
    for a in accts:
        head = [f"**{a.nickname or 'Account'} …{a.number[-4:]}**"]
        if a.net_liq is not None:
            head.append(f"Net liq **${a.net_liq:,.0f}**")
        if a.bp is not None:
            head.append(f"Option buying power ${a.bp:,.0f}")
        parts.append(" · ".join(head))
        by: dict[str, list[Leg]] = {}
        for l in a.legs:
            by.setdefault(l.under, []).append(l)
        blocks = [trade_block(u, ls, today, earnings.get(u)) for u, ls in by.items()]
        # urgent first, then to-dos, then the rest; soonest first
        def key(b: str):
            return (0 if b.startswith("🔴") else 1 if b.startswith("🟡") else 2,
                    min([int(x) for x in re.findall(r"\((\d+) days\)", b)] or [999]))
        parts += sorted(blocks, key=key)
        if not blocks:
            parts.append("No option trades.")
        if a.shares:
            parts.append("**Shares (no options):** " + " · ".join(f"{s} {_money(p)}" for s, p in a.shares))
    return "\n\n".join(parts)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


async def fetch() -> tuple[list[Acct], dict[str, date]]:
    from tastytrade import Account
    from .data import Tasty, open_session

    out: list[Acct] = []
    async with open_session() as session:
        tt = Tasty(session)
        for acct in await Account.get(session):
            if getattr(acct, "is_closed", False):
                continue
            a = Acct(number=acct.account_number, nickname=(acct.nickname or acct.account_type_name or "").strip())
            try:
                b = await acct.get_balances(session)
                a.net_liq, a.bp = _f(b.net_liquidating_value), _f(b.derivative_buying_power)
            except Exception as e:
                log.warning("balances: %s", e)
            for p in await acct.get_positions(session, include_marks=True):
                qty = int(_f(p.quantity) or 0) * (-1 if str(p.quantity_direction).lower().endswith("short") else 1)
                mult = _f(p.multiplier) or 1
                mark = _f(p.mark_price) or _f(p.mark) or _f(p.close_price) or 0
                pnl = (mark - (_f(p.average_open_price) or 0)) * qty * mult
                kind = str(p.instrument_type)
                if "Option" in kind:
                    o = parse_occ(p.symbol)
                    if o:
                        a.legs.append(Leg(o[0], o[1], o[2], o[3], qty, pnl))
                elif "Equity" in kind:
                    a.shares.append((p.symbol, pnl))
            out.append(a)
        unders = sorted({l.under for a in out for l in a.legs})
        earnings = await tt.earnings(unders) if unders else {}
    return out, earnings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    today = datetime.now(timezone(timedelta(hours=-8))).date()
    sec = {"key": "positions", "title": TITLE, "text": "", "error": ""}
    try:
        accts, earnings = asyncio.run(fetch())
        sec["text"] = build_text(accts, today, earnings)
    except Exception as e:
        log.exception("positions failed")
        sec["error"] = "Couldn't get this part: tastytrade didn't answer (" + str(e)[:120] + ")"
    OUT.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sections": [sec]}))
    print("wrote", OUT.name, "error" if sec["error"] else "ok")


if __name__ == "__main__":
    main()
