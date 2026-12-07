"""Build Great Harvest, Double Harvest and Structured Note setups from an
option chain, check them against the cheat-sheet rules, and summarize each
ticker for the morning report.

Math (Option Harvest Calculator / Knowledge Coach):
- Great Harvest: sell ATM put + ATM call (same strike), buy the next call up.
  Cost basis = strike - credit. Moon profit = credit - call width.
  Return = moon profit / cost basis, annualized by whole trades a year.
- Double Harvest: sell put at the WITI, sell a ~40-45 delta call, buy the next
  call up. Range return = credit / cost basis, annualized by whole trades.
  Moon profit (credit - width) must be zero or more.
- Structured Note: sell a put at/below the WITI with 15%+ protection, buy the
  next put down. Max loss = width - credit. Yield on risk = credit / max loss,
  annualized x 365 / days.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from .witi import Zone

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class StrikeRow:
    strike: float
    call_mid: float | None
    put_mid: float | None
    call_delta: float | None = None
    put_iv: float | None = None
    put_bid: float | None = None  # natural prices, for the Structured Note
    put_ask: float | None = None


@dataclass
class Rules:
    min_dte: int = 45
    max_dte: int = 53
    target_dte: int = 50
    harvest_min_annualized: float = 16.0
    harvest_max_position_pct: float = 11.0
    note_min_protection: float = 15.0
    note_min_annualized_short: float = 80.0
    note_min_annualized_long: float = 25.0
    note_short_term_max_dte: int = 90
    note_long_dte: int = 180
    note_mid_dte: int = 60
    note_width_pct: float = 5.0  # put spread width, % of the stock price (0 = one strike)
    note_max_loss_pct: float = 1.0
    note_max_credit_of_width: float = 60.0
    dh_call_delta_low: float = 0.40
    dh_call_delta_high: float = 0.45
    earnings_block_days: int = 7
    price_wait_pct: float = 10.0
    verify_recent_test_weeks: int = 4
    size_limit: bool = True  # False: the position cap and max loss are a warning (your call), not a block


@dataclass
class Setup:
    kind: str  # gh, dh, note
    name: str
    put: float
    credit: float
    cs: float | None = None  # short call
    cl: float | None = None  # long call
    lp: float | None = None  # long put (note)
    checks: list[tuple[str, str, str]] = field(default_factory=list)  # (state, label, detail)
    ret: float = 0.0  # annualized %, the number that must clear the floor
    cost_basis: float | None = None
    max_loss: float | None = None
    exp: date | None = None
    dte: int | None = None

    @property
    def passes(self) -> bool:
        return all(s != FAIL for s, _, _ in self.checks)


def whole_trades(dte: int) -> int:
    return max(1, 365 // dte)


def money(x: float) -> str:
    return f"${x:,.2f}"


def strike_txt(x: float) -> str:
    return f"${x:g}"


def prob_above(price: float, level: float, iv: float | None, dte: int) -> float | None:
    """Chance the stock finishes above `level` (lognormal, no drift)."""
    if not iv or iv <= 0 or level <= 0 or dte <= 0:
        return None
    t = dte / 365
    d2 = (math.log(price / level) - 0.5 * iv * iv * t) / (iv * math.sqrt(t))
    return 0.5 * (1 + math.erf(d2 / math.sqrt(2)))


def pick_expiration(expirations: list[tuple[date, int]], rules: Rules) -> tuple[date, int] | None:
    ok = [e for e in expirations if rules.min_dte <= e[1] <= rules.max_dte]
    if not ok:
        return None
    return min(ok, key=lambda e: (abs(e[1] - rules.target_dte), e[1]))


def pick_note_long(expirations: list[tuple[date, int]], rules: Rules) -> tuple[date, int] | None:
    """The first expiration at least note_long_dte days out, for a long Structured Note."""
    ok = [e for e in expirations if e[1] >= rules.note_long_dte]
    return min(ok, key=lambda e: e[1]) if ok else None


def pick_note_mid(expirations: list[tuple[date, int]], rules: Rules) -> tuple[date, int] | None:
    """A second short-term Structured Note: the expiration nearest note_mid_dte days, past the 45–53 window."""
    ok = [e for e in expirations if rules.max_dte < e[1] <= rules.note_short_term_max_dte]
    return min(ok, key=lambda e: (abs(e[1] - rules.note_mid_dte), e[1])) if ok else None


def note_cap(price: float, zone: Zone, rules: Rules) -> float:
    """Highest strike a Structured Note may sell: at or below the zone top, with the minimum protection."""
    return min(zone.top, price * (1 - rules.note_min_protection / 100))


def _priced(rows: list[StrikeRow]) -> list[StrikeRow]:
    return sorted((r for r in rows if r.call_mid is not None or r.put_mid is not None),
                  key=lambda r: r.strike)


def _next_above(rows: list[StrikeRow], k: float) -> StrikeRow | None:
    return next((r for r in rows if r.strike > k and r.call_mid is not None), None)


def _next_below(rows: list[StrikeRow], k: float) -> StrikeRow | None:
    return next((r for r in reversed(rows) if r.strike < k and r.put_mid is not None), None)


def _size_check(cb: float, portfolio: float | None, rules: Rules) -> tuple[str, str, str]:
    if portfolio is None:  # graded without an account (the demo): size is up to the trader
        return (OK, "Position cap not checked (depends on account size)", f"about ${cb * 100:,.0f} if assigned")
    pct = cb * 100 / portfolio * 100
    detail = f"about ${cb * 100:,.0f} if assigned, {pct:.1f}% of portfolio"
    if pct <= rules.harvest_max_position_pct:
        return (OK, f"Fits your {rules.harvest_max_position_pct:g}% position cap", detail)
    if rules.size_limit:
        return (FAIL, f"Fits your {rules.harvest_max_position_pct:g}% position cap", detail)
    return (WARN, f"Over your {rules.harvest_max_position_pct:g}% position cap: your call", detail)


def great_harvest(rows, price, zone: Zone, dte, portfolio, rules: Rules) -> Setup | None:
    rows = _priced(rows)
    atm = min((r for r in rows if r.call_mid is not None and r.put_mid is not None),
              key=lambda r: abs(r.strike - price), default=None)
    if atm is None:
        return None
    up = _next_above(rows, atm.strike)
    if up is None:
        return None
    credit = round(atm.put_mid + atm.call_mid - up.call_mid, 2)
    width = up.strike - atm.strike
    cb = round(atm.strike - credit, 2)
    moon = credit - width
    ret = moon / cb * 100 * whole_trades(dte)
    s = Setup("gh", "Great Harvest", put=atm.strike, cs=atm.strike, cl=up.strike,
              credit=credit, ret=round(ret, 1), cost_basis=cb)
    s.checks = [
        (OK if cb <= zone.top else FAIL, "Cost basis inside the WITI",
         f"{money(cb)} vs zone {money(zone.bottom)}–{money(zone.top)}"),
        (OK if ret >= rules.harvest_min_annualized else FAIL,
         f"{rules.harvest_min_annualized:g}% a year or better (moon case)", f"{ret:.1f}%"),
        (OK if moon >= 0 else FAIL, "Moon check: credit covers the call width",
         f"{money(credit)} vs {money(width)}"),
        _size_check(cb, portfolio, rules),
    ]
    return s


def double_harvest(rows, price, zone: Zone, dte, portfolio, rules: Rules) -> Setup | None:
    rows = _priced(rows)
    put = next((r for r in reversed(rows) if r.strike <= zone.top and r.put_mid is not None), None)
    if put is None:
        return None
    lo, hi = rules.dh_call_delta_low, rules.dh_call_delta_high
    calls = [r for r in rows if r.strike > price and r.call_mid is not None and r.call_delta is not None]
    if not calls:
        return None
    short = min(calls, key=lambda r: (0 if lo <= r.call_delta <= hi else 1,
                                      abs(r.call_delta - (lo + hi) / 2)))
    long_ = _next_above(rows, short.strike)
    if long_ is None:
        return None
    credit = round(put.put_mid + short.call_mid - long_.call_mid, 2)
    width = long_.strike - short.strike
    cb = round(put.strike - credit, 2)
    ret = credit / cb * 100 * whole_trades(dte)
    s = Setup("dh", "Double Harvest", put=put.strike, cs=short.strike, cl=long_.strike,
              credit=credit, ret=round(ret, 1), cost_basis=cb)
    s.checks = [
        (OK if put.strike <= zone.top else FAIL, "Put sold at the WITI",
         f"{strike_txt(put.strike)} vs zone top {money(zone.top)}"),
        (OK if cb <= zone.top else WARN, "Cost basis inside the WITI", money(cb)),
        (OK if ret >= rules.harvest_min_annualized else FAIL,
         f"{rules.harvest_min_annualized:g}% a year or better (range case)", f"{ret:.1f}%"),
        (OK if credit >= width else FAIL, "Moon check: credit covers the call width",
         f"{money(credit)} vs {money(width)}"),
        _size_check(cb, portfolio, rules),
    ]
    if short.call_delta is not None and not lo <= short.call_delta <= hi:
        s.checks.insert(1, (WARN, f"Short call at {lo:.0%}–{hi:.0%} delta", f"{short.call_delta:.0%}"))
    return s


def _note_long_put(rows, short_strike: float, price: float, rules: Rules) -> StrikeRow | None:
    """The long put about note_width_pct of the price under the short put (the nearest strike to that)."""
    below = [r for r in rows if r.strike < short_strike and r.put_mid is not None]
    if not below:
        return None
    if rules.note_width_pct <= 0:
        return max(below, key=lambda r: r.strike)
    target = short_strike - price * rules.note_width_pct / 100
    return min(below, key=lambda r: (abs(r.strike - target), -r.strike))


def structured_note(rows, price, zone: Zone, dte, portfolio, rules: Rules) -> Setup | None:
    rows = _priced(rows)
    cap = note_cap(price, zone, rules)
    short = next((r for r in reversed(rows) if r.strike <= cap and r.put_mid is not None), None)
    if short is None:
        return None
    long_ = _note_long_put(rows, short.strike, price, rules)
    if long_ is None:
        return None
    # Price the note as it would fill: sell the short put at the bid, buy the long put at the ask.
    natural = short.put_bid is not None and long_.put_ask is not None
    credit = round(short.put_bid - long_.put_ask, 2) if natural else round(short.put_mid - long_.put_mid, 2)
    width = short.strike - long_.strike
    max_loss = round(width - credit, 2)
    if credit <= 0 or max_loss <= 0:
        return None
    ann = credit / max_loss * 100 * 365 / dte
    floor = rules.note_min_annualized_short if dte <= rules.note_short_term_max_dte else rules.note_min_annualized_long
    prot = (price - short.strike) / price * 100
    loss_pct = None if portfolio is None else max_loss * 100 / portfolio * 100
    s = Setup("note", "Structured Note", put=short.strike, lp=long_.strike, credit=credit,
              ret=round(ann, 1), max_loss=max_loss)
    of_width = credit / width * 100
    s.checks = [
        (OK if of_width <= rules.note_max_credit_of_width else FAIL,
         f"Credit under {rules.note_max_credit_of_width:g}% of the width (quotes look real)",
         f"{money(credit)} on a {money(width)} spread, {of_width:.0f}%, "
         + ("bid/ask" if natural else "mid prices, no bid/ask")),
        (OK if short.strike <= zone.top else FAIL, "Short put at or below the WITI",
         f"{strike_txt(short.strike)} vs zone top {money(zone.top)}"),
        (OK if prot >= rules.note_min_protection else FAIL,
         f"{rules.note_min_protection:g}% protection or better", f"{prot:.1f}%"),
        (OK if ann >= floor else FAIL, f"{floor:g}% a year or better (yield on risk)", f"{ann:.0f}%"),
        (OK, "Max loss not checked (depends on account size)", f"${max_loss * 100:,.0f}")
        if loss_pct is None else
        (OK, f"Max loss within {rules.note_max_loss_pct:g}% of portfolio", f"${max_loss * 100:,.0f}, {loss_pct:.2f}%")
        if loss_pct <= rules.note_max_loss_pct else
        (FAIL if rules.size_limit else WARN,
         f"Max loss within {rules.note_max_loss_pct:g}% of portfolio" if rules.size_limit
         else f"Max loss over {rules.note_max_loss_pct:g}% of portfolio: your call",
         f"${max_loss * 100:,.0f}, {loss_pct:.2f}%"),
    ]
    return s


@dataclass
class TickerInput:
    symbol: str
    price: float
    zone: Zone | None
    today: date
    expiration: date | None = None
    dte: int | None = None
    rows: list[StrikeRow] = field(default_factory=list)
    earnings: date | None = None
    # Extra Structured Note expirations priced on their own: (expiration, dte, rows).
    note_legs: list[tuple[date, int, list[StrikeRow]]] = field(default_factory=list)


def _rank(s: Setup) -> tuple:
    fails = sum(1 for st, _, _ in s.checks if st == FAIL)
    pref = {"gh": 0, "dh": 1, "note": 2}[s.kind]
    return (fails, pref, -s.ret)


def _note_row(n: Setup, rules: Rules) -> dict:
    risk = n.max_loss or 0
    per = n.credit / risk * 100 if risk else 0.0
    fails = [label for st, label, _ in n.checks if st == FAIL]
    return {"exp": f"{n.exp:%b %-d}", "days": n.dte, "put": n.put, "lp": n.lp, "credit": n.credit,
            "ret": n.ret, "per45": round(per * 45 / n.dte, 2),
            "floor": rules.note_min_annualized_long if n.dte >= rules.note_long_dte else rules.note_min_annualized_short,
            "fails": fails}


def evaluate(t: TickerInput, portfolio: float | None, rules: Rules) -> dict | None:
    """Grade one ticker. portfolio=None skips the account-size rules (position cap, max loss)."""
    """One card for the morning report, or None when there's no valid zone."""
    z = t.zone
    if z is None:
        return None
    above = (t.price - z.top) / z.top * 100
    recent = [d for d in z.tests if (t.today - d).days <= rules.verify_recent_test_weeks * 7]
    zone_state = WARN if (recent or not z.strong_departure) else OK
    zone_notes = []
    if recent:
        zone_notes.append(f"A wick dipped into the zone the week of {recent[-1]:%b %-d}. Open the weekly chart and confirm it held.")
    if not z.strong_departure:
        zone_notes.append("The departure candle is small. Check it is a real explosive green candle before trusting this zone.")
    card = {
        "t": t.symbol, "p": round(t.price, 2), "zl": round(z.bottom, 2), "zh": round(z.top, 2),
        "pa": round(z.pa_top, 2), "base": z.base.day.isoformat(), "zone": zone_state,
        "tested": [d.isoformat() for d in z.tests],
    }
    days_to_earn = (t.earnings - t.today).days if t.earnings else None
    earn_block = days_to_earn is not None and 0 <= days_to_earn <= rules.earnings_block_days
    if t.earnings and days_to_earn is not None and days_to_earn >= 0:
        card["earn"] = f"{t.earnings:%b %-d}"
        card["earnBlock"] = earn_block

    harvest = above <= rules.price_wait_pct and t.dte is not None
    setups: list[Setup] = []
    rows_of: dict[int, list[StrikeRow]] = {}

    def add(s, exp, dte, rows):
        if s:
            s.exp, s.dte = exp, dte
            rows_of[id(s)] = rows
            setups.append(s)

    notes: list[Setup] = []  # every Structured Note priced, by expiration, for the comparison table
    empty: list[tuple[date, int]] = []  # expirations where the note pays nothing at bid/ask
    if harvest:
        for b in (great_harvest, double_harvest, structured_note):
            s = b(t.rows, t.price, z, t.dte, portfolio, rules)
            add(s, t.expiration, t.dte, t.rows)
            if b is structured_note:
                if s:
                    notes.append(s)
                else:
                    empty.append((t.expiration, t.dte))
    for exp, dte, rows in t.note_legs:
        s = structured_note(rows, t.price, z, dte, portfolio, rules)
        if s:
            s.exp, s.dte = exp, dte
            notes.append(s)
        else:
            empty.append((exp, dte))
        # Away from the zone, a note leads the card only when it clears every rule but size.
        if s and not harvest and any(st == FAIL for st, label, _ in s.checks if "Max loss" not in label):
            s = None
        add(s, exp, dte, rows)
    rows_n = [_note_row(n, rules) for n in notes] + [
        {"exp": f"{e:%b %-d}", "days": d, "put": None, "lp": None, "credit": None, "ret": None, "per45": None,
         "floor": rules.note_min_annualized_long if d >= rules.note_long_dte else rules.note_min_annualized_short,
         "fails": ["No credit at bid/ask: the short put's bid doesn't cover the long put's ask"]}
        for e, d in empty if e is not None]
    if rows_n:
        card["notes"] = sorted(rows_n, key=lambda n: n["days"])

    if not setups and not harvest:
        why = (f"Good zone, but price is {above:.1f}% above it. Waiting until it gets within {rules.price_wait_pct:g}%."
               if above > rules.price_wait_pct else f"No expiration {rules.min_dte}–{rules.max_dte} days out to price.")
        card.update(s="Not priced", kind="dh", tone="watch", status="Wait for price", score=max(0, 40 - int(above)),
                    note=why, size="ok")
        return card

    if not setups:
        card.update(s="Not priced", kind="dh", tone="watch", status="No quotes", score=20,
                    note="The option chain had no usable quotes this morning.", size="ok")
        return card
    best = min(setups, key=_rank)

    def finish(best: Setup, card: dict) -> dict:

        long_note = best.kind == "note" and best.dte >= rules.note_long_dte
        entry = ((OK, f"Long note {rules.note_long_dte}+ days out", f"{best.dte} days") if long_note else
                 (OK, f"Short note {rules.min_dte}–{rules.note_short_term_max_dte} days out", f"{best.dte} days")
                 if best.kind == "note" else
                 (OK if rules.min_dte <= best.dte <= rules.max_dte else WARN,
                  f"Entry {rules.min_dte}–{rules.max_dte} days out", f"{best.dte} days"))
        checks = [entry] + best.checks
        if t.earnings and days_to_earn is not None and 0 <= days_to_earn:
            if earn_block:
                checks.append((FAIL, f"Earnings {t.earnings:%b %-d}, too soon", "wait for the report"))
            elif best.exp and t.earnings <= best.exp:
                checks.append((WARN, f"Earnings {t.earnings:%b %-d}, before expiry", "your call: thesis intact?"))
        size_state = next((s for s, label, _ in checks if "cap" in label or "Max loss" in label), OK)
        rule_fails = [label for s, label, _ in checks if s == FAIL and "Earnings" not in label and "cap" not in label
                      and "Max loss" not in label]

        if earn_block:
            tone, status = "blocked", f"Earnings {t.earnings:%b %-d}"
        elif rule_fails or size_state == FAIL:
            tone = "watch"
            first = (rule_fails or ["Over size cap"])[0]
            status = ("Check quotes" if "quotes" in first else "Thin return" if "year" in first else "Over size cap" if "cap" in first or "Max loss" in first
                      else "Moon check fails" if "Moon" in first else "Outside zone")
        elif zone_state == WARN:
            tone, status = "verify", "Verify WITI"
        else:
            tone, status = "ready", "Ready"

        iv = next((r.put_iv for r in sorted(rows_of[id(best)], key=lambda r: abs(r.strike - (best.cost_basis or best.put)))
                   if r.put_iv), None)
        win = prob_above(t.price, best.cost_basis or best.put, iv, best.dte)

        floor = (rules.note_min_annualized_long if long_note else rules.note_min_annualized_short) if best.kind == "note" \
            else rules.harvest_min_annualized
        score = 50 + min(25, (best.ret - floor) * (0.25 if best.kind == "note" else 1))
        score -= 15 * sum(1 for s, _, _ in checks if s == FAIL)
        score -= 5 * sum(1 for s, _, _ in checks if s == WARN)
        if win:
            score += (win - 0.7) * 50
        score = int(max(0, min(100, round(score))))
        if tone == "ready":
            score = max(score, 70)
        elif score >= 70:
            score = 69

        note_bits = []
        if best.kind != "note" and best.cost_basis is not None:
            note_bits.append(f"Cost basis {money(best.cost_basis)} {'sits inside' if z.bottom <= best.cost_basis <= z.top else 'is below' if best.cost_basis < z.bottom else 'is above'} the WITI.")
        if best.kind == "note":
            note_bits.append(f"Sold put {strike_txt(best.put)} is {(t.price - best.put) / t.price * 100:.1f}% under today's price.")
        for s, label, detail in checks:
            if s == FAIL:
                note_bits.append(f"Fails: {label.lower()} ({detail}).")
        note_bits += zone_notes

        card.update(
            s=best.name, kind=best.kind, put=best.put, cs=best.cs, cl=best.cl, lp=best.lp,
            credit=best.credit, days=best.dte, exp=f"{best.exp:%b %-d}", expDate=best.exp.isoformat(),
            tone=tone, status=status, ret=best.ret, score=score,
            win=f"{win * 100:.0f}%" if win is not None else "—",
            size=size_state, checks=[list(c) for c in checks], note=" ".join(note_bits),
            alts=[{"s": s.name + (f" {s.dte}d" if s.kind == "note" else ""), "ret": s.ret, "pass": s.passes}
                  for s in setups if s is not best],
        )
        return card

    out = finish(best, dict(card))
    # Structured Notes in two groups: around 45 days (the 45–53 entry window) and further out.
    sn = {}
    for key, inside in (("near", lambda d: d <= rules.max_dte), ("far", lambda d: d > rules.max_dte)):
        group = [s for s in setups if s.kind == "note" and inside(s.dte)]
        if group:
            n = min(group, key=_rank)
            v = finish(n, {k: v for k, v in card.items() if k != "notes"})
            v.pop("alts", None)
            sn[key] = v
    if sn:
        out["sn"] = sn
    return out
