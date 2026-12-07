from datetime import date, timedelta

import pytest

from scanner.trades import (FAIL, OK, Rules, StrikeRow, TickerInput, double_harvest, evaluate,
                            great_harvest, pick_expiration, prob_above, structured_note, whole_trades)
from scanner.witi import Candle, best_zone, find_zones, is_base

R = Rules()


def wk(i):
    return date(2026, 1, 5) + timedelta(weeks=i)


def flat(n, price=50.0, start=0):
    """Quiet weeks with small bodies, no base candles (wicks shorter than body)."""
    return [Candle(wk(start + i), price, price + 0.6, price - 0.6, price + 0.5 if i % 2 else price - 0.5)
            for i in range(n)]


def base_and_departure(i, body_top=46.0):
    base = Candle(wk(i), body_top - 0.3, body_top + 1.1, body_top - 2.2, body_top)  # wicks > body
    dep = Candle(wk(i + 1), body_top + 0.1, body_top + 6.6, body_top - 1.8, body_top + 6.4)  # big green
    return [base, dep]


# ---------- WITI ----------

def test_base_candle_needs_long_wicks_both_ways():
    assert is_base(Candle(wk(0), 45.2, 47.1, 43.9, 45.8))
    assert not is_base(Candle(wk(0), 45.0, 47.0, 44.9, 46.5))  # no lower wick


def test_zone_box_runs_from_base_body_top_to_lowest_wick():
    candles = flat(20, 46) + base_and_departure(20) + flat(5, 53, 22)
    zones = find_zones(candles)
    assert len(zones) == 1
    z = zones[0]
    assert z.top == 46.0
    assert z.bottom == pytest.approx(43.8)  # base low 43.8 vs departure low 44.2
    assert z.pa_top == pytest.approx(47.1)
    assert z.valid and z.strong_departure


def test_red_departure_is_not_a_zone():
    base = Candle(wk(20), 45.7, 47.1, 43.8, 46.0)
    red = Candle(wk(21), 46.0, 46.5, 39.0, 39.5)
    assert find_zones(flat(20, 46) + [base, red] + flat(3, 40, 22)) == []


def test_wick_below_bottom_invalidates_even_if_close_is_inside():
    candles = flat(20, 46) + base_and_departure(20) + flat(3, 53, 22)
    candles.append(Candle(wk(25), 46.5, 47.0, 43.1, 45.0))  # wick under 43.80
    z = find_zones(candles)[0]
    assert not z.valid and z.invalidated_on == wk(25)
    assert best_zone([z], 50) is None


def test_wick_into_zone_that_holds_is_tested():
    candles = flat(20, 46) + base_and_departure(20) + flat(3, 53, 22)
    candles.append(Candle(wk(25), 47.5, 48.0, 44.2, 47.0))
    z = find_zones(candles)[0]
    assert z.valid and z.tests == [wk(25)]


def test_best_zone_is_nearest_valid_one_below_price():
    old = find_zones(flat(20, 30) + base_and_departure(20, 30.0) + flat(3, 37, 22))[0]
    new = find_zones(flat(20, 46) + base_and_departure(20) + flat(3, 53, 22))[0]
    assert best_zone([old, new], 50) is new
    assert best_zone([old, new], 40) is old


# ---------- math, against the Option Harvest Calculator worked examples ----------

def rows_for(credit_parts):
    return [StrikeRow(k, c, p, d, 0.35) for k, c, p, d in credit_parts]


def test_great_harvest_sofi_example():
    # SoFi $17, sell 17 put + 17 call, buy 18 call, net credit $2.08 -> cost basis $14.92, moon $1.08
    rows = rows_for([(17, 1.20, 1.38, 0.5), (18, 0.50, 2.0, 0.3)])
    z = find_zones(flat(20, 15) + base_and_departure(20, 15.0) + flat(3, 18, 22))[0]
    s = great_harvest(rows, 17.0, z, 53, 100_000, R)
    assert s.credit == 2.08 and s.cost_basis == 14.92
    assert s.ret == pytest.approx(1.08 / 14.92 * 100 * 6, abs=0.1)  # class shortcut: x6 at 53 days
    assert s.passes


def test_double_harvest_sofi_example():
    # sell 16 put, sell 18 call, buy 19 call, credit $1.49 -> cost basis $14.51, range 10.3% a trade
    rows = rows_for([(16, 2.0, 0.99, 0.6), (17, 1.2, 1.4, 0.5), (18, 0.80, 2.0, 0.42), (19, 0.30, 2.8, 0.25)])
    z = find_zones(flat(20, 16) + base_and_departure(20, 16.0) + flat(3, 19, 22))[0]
    s = double_harvest(rows, 17.0, z, 53, 100_000, R)
    assert (s.put, s.cs, s.cl, s.credit, s.cost_basis) == (16, 18, 19, 1.49, 14.51)
    assert s.ret == pytest.approx(1.49 / 14.51 * 100 * 6, abs=0.1)
    assert s.passes


def test_structured_note_micron_example():
    # Micron $899, sell 750 put, buy 740 put, credit $3.10, 53 DTE -> 309% a year, 16.6% protection
    rows = [StrikeRow(740, None, 9.0), StrikeRow(750, None, 12.10), StrikeRow(760, None, 15.0)]
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    s = structured_note(rows, 899.0, z, 53, 100_000, R)
    assert (s.put, s.lp, s.credit, s.max_loss) == (750, 740, 3.10, 6.90)
    assert s.ret == pytest.approx(309.4, abs=0.2)
    assert s.passes


def test_thin_double_harvest_fails_floor_and_moon_check():
    # the FCX case: $0.72 credit on a $1 call width
    rows = rows_for([(44, 1.0, 0.52, 0.6), (47, 0.40, 2.5, 0.42), (48, 0.20, 3.4, 0.3)])
    z = find_zones(flat(20, 44.5) + base_and_departure(20, 44.5) + flat(3, 45, 22))[0]
    s = double_harvest(rows, 44.8, z, 50, 100_000, R)
    states = {label.split(":")[0]: st for st, label, _ in s.checks}
    assert states["Moon check"] == FAIL
    assert not s.passes


def test_position_cap_is_eleven_percent():
    rows = rows_for([(320, 12.0, 14.0, 0.5), (330, 7.0, 20.0, 0.35)])
    z = find_zones(flat(20, 300) + base_and_departure(20, 300.0) + flat(3, 321, 22))[0]
    s = great_harvest(rows, 321.0, z, 50, 100_000, R)  # cost basis ~$301 -> $30k, 30% of $100k
    cap = [c for c in s.checks if "cap" in c[1]][0]
    assert cap[0] == FAIL


def test_whole_trades_and_expiration_pick():
    assert whole_trades(45) == 8 and whole_trades(53) == 6 and whole_trades(50) == 7
    exps = [(date(2027, 1, 15), 42), (date(2027, 1, 22), 49), (date(2027, 1, 29), 56)]
    assert pick_expiration(exps, R) == (date(2027, 1, 22), 49)
    assert pick_expiration([(date(2027, 1, 15), 42)], R) is None


def test_prob_above():
    assert prob_above(50, 50, 0.3, 50) == pytest.approx(0.48, abs=0.02)
    assert prob_above(50, 40, 0.3, 50) > 0.9


# ---------- the morning card ----------

def sofi_input(**kw):
    z = find_zones(flat(20, 16) + base_and_departure(20, 16.0) + flat(3, 19, 22))[0]
    rows = rows_for([(16, 2.0, 0.99, 0.6), (17, 1.2, 1.4, 0.5), (18, 0.80, 2.0, 0.42), (19, 0.30, 2.8, 0.25)])
    base = dict(symbol="SOFI", price=17.0, zone=z, today=date(2026, 12, 4),
                expiration=date(2027, 1, 23), dte=50, rows=rows)
    base.update(kw)
    return TickerInput(**base)


def test_card_ready_when_every_rule_passes():
    c = evaluate(sofi_input(), 100_000, R)
    assert c["tone"] == "ready" and c["score"] >= 70
    assert all(st != FAIL for st, _, _ in c["checks"])


def test_earnings_inside_a_week_blocks():
    c = evaluate(sofi_input(earnings=date(2026, 12, 9)), 100_000, R)
    assert c["tone"] == "blocked" and c["status"] == "Earnings Dec 9"


def test_earnings_before_expiry_is_a_warning():
    c = evaluate(sofi_input(earnings=date(2027, 1, 14)), 100_000, R)
    assert c["tone"] == "ready"
    assert any(st == "warn" and "Earnings" in label for st, label, _ in c["checks"])


def test_price_far_above_zone_waits():
    c = evaluate(sofi_input(price=19.5), 100_000, R)
    assert c["tone"] == "watch" and c["status"] == "Wait for price"


def test_recent_test_of_zone_asks_to_verify():
    z = find_zones(flat(20, 16) + base_and_departure(20, 16.0) + flat(3, 19, 22)
                   + [Candle(date(2026, 11, 23), 17.5, 17.8, 15.5, 17.2)])[0]
    c = evaluate(sofi_input(zone=z), 100_000, R)
    assert c["tone"] == "verify"


def test_no_zone_no_card():
    assert evaluate(sofi_input(zone=None), 100_000, R) is None


def test_note_priced_at_bid_and_ask():
    # mids say $3.10, but selling at the 11.80 bid and buying at the 9.30 ask gets $2.50
    rows = [StrikeRow(740, None, 9.0, put_bid=8.70, put_ask=9.30),
            StrikeRow(750, None, 12.10, put_bid=11.80, put_ask=12.40)]
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    s = structured_note(rows, 899.0, z, 53, 100_000, R)
    assert (s.credit, s.max_loss) == (2.50, 7.50)
    assert s.passes


def test_note_credit_too_close_to_width_is_flagged():
    # the AEO case: $0.38 credit on a $0.50 spread (76% of the width) is a quote problem
    rows = [StrikeRow(17, None, 0.20), StrikeRow(17.5, None, 0.58)]
    z = find_zones(flat(20, 19.5) + base_and_departure(20, 19.5) + flat(3, 22, 22))[0]
    s = structured_note(rows, 22.0, z, 50, 100_000, R)
    assert s.credit == 0.38 and not s.passes
    assert s.checks[0][0] == "fail" and "quotes" in s.checks[0][1]


def test_long_note_expiration_is_first_one_180_days_out():
    from scanner.trades import pick_note_long
    exps = [(date(2027, 1, 22), 49), (date(2027, 5, 21), 168), (date(2027, 6, 18), 196), (date(2028, 1, 21), 413)]
    assert pick_note_long(exps, R) == (date(2027, 6, 18), 196)
    assert pick_note_long(exps[:2], R) is None


def _far_above(note_rows, dte=196):
    from scanner.trades import TickerInput, evaluate
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    t = TickerInput("MU", 900.0, z, date(2026, 12, 5))
    t.note_legs = [(date(2026, 12, 5) + timedelta(days=dte), dte, note_rows)]
    return evaluate(t, 100_000, R)


def test_note_priced_even_when_price_is_far_above_the_zone():
    # 20% above the zone: harvests wait, but a long note that clears the rules shows
    card = _far_above([StrikeRow(740, None, 20.0), StrikeRow(750, None, 26.0)])
    assert card["kind"] == "note" and card["days"] == 196 and card["put"] == 750
    assert card["checks"][0][1] == "Long note 180+ days out"
    assert any("25% a year" in c[1] and c[0] == "ok" for c in card["checks"])


def test_failing_note_far_from_zone_stays_waiting():
    card = _far_above([StrikeRow(740, None, 20.0), StrikeRow(750, None, 21.0)])  # $1 on $10, ~21%/yr
    assert card["status"] == "Wait for price" and card["s"] == "Not priced"


def test_rate_limit_is_retried(monkeypatch):
    import asyncio
    from scanner import data
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("Couldn't parse response: 429 Too Many Requests")
        return "ok"

    async def no_sleep(_):
        pass
    monkeypatch.setattr(data.asyncio, "sleep", no_sleep)
    assert asyncio.run(data._retry(flaky)) == "ok" and len(calls) == 3


def test_errors_are_one_short_line():
    from scanner.scan import short_error
    page = RuntimeError("Couldn't parse response: <html><head><title>429 Too Many Requests</title></head></html>")
    assert short_error(page) == "tastytrade was busy, too many requests"
    assert short_error(RuntimeError("<b>bad</b>   thing")) == "bad thing"


def test_strike_rows_streams_greeks_unless_told_not_to(monkeypatch):
    """Win chance needs put IVs: strike_rows must ask the streamer for Greeks by default."""
    import asyncio
    from types import SimpleNamespace as NS
    from scanner import data

    async def no_quotes(session, options):
        return []
    monkeypatch.setattr(data, "get_market_data_by_type", no_quotes)
    subscribed = []

    class FakeStreamer:
        async def subscribe(self, cls, syms):
            subscribed.extend(syms)

        async def unsubscribe(self, cls, syms):
            pass

    async def drain(st, cls, quiet, limit, want=None):
        return []
    monkeypatch.setattr(data, "_drain", drain)
    k = NS(strike_price=17, call="C", put="P", call_streamer_symbol=".C", put_streamer_symbol=".P")
    tt = data.Tasty(object())
    asyncio.run(tt.strike_rows([k], 10, 20, streamer=FakeStreamer()))
    assert subscribed == [".C", ".P"]
    subscribed.clear()
    asyncio.run(tt.strike_rows([k], 10, 20, streamer=FakeStreamer(), with_greeks=False))
    assert subscribed == []


def test_mid_note_expiration_is_nearest_60_days_past_the_45_window():
    from scanner.trades import pick_note_mid
    exps = [(date(2027, 1, 22), 49), (date(2027, 1, 29), 56), (date(2027, 2, 5), 63), (date(2027, 3, 19), 105)]
    assert pick_note_mid(exps, R) == (date(2027, 2, 5), 63)
    assert pick_note_mid(exps[:1], R) is None


def test_every_note_expiration_is_listed_even_when_it_fails():
    from scanner.trades import TickerInput, evaluate
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    t = TickerInput("MU", 900.0, z, date(2026, 12, 5))
    t.note_legs = [(date(2027, 1, 22), 48, [StrikeRow(740, None, 9.0), StrikeRow(750, None, 12.10)]),   # ~309%/yr, passes
                   (date(2027, 2, 5), 62, [StrikeRow(740, None, 9.0), StrikeRow(750, None, 9.5)]),      # thin, fails
                   (date(2027, 6, 18), 195, [StrikeRow(740, None, 20.0), StrikeRow(750, None, 26.0)])]
    card = evaluate(t, 100_000, R)
    assert [n["days"] for n in card["notes"]] == [48, 62, 195]
    assert card["notes"][1]["fails"] and not card["notes"][0]["fails"]
    assert card["notes"][0]["floor"] == 80 and card["notes"][2]["floor"] == 25
    assert card["notes"][0]["per45"] == round(3.10 / 6.90 * 100 * 45 / 48, 2)
    assert card["kind"] == "note" and card["checks"][0][1] == "Short note 45–90 days out"


def test_note_with_no_credit_is_listed_not_dropped():
    from scanner.trades import TickerInput, evaluate
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    t = TickerInput("MU", 900.0, z, date(2026, 12, 5))
    t.note_legs = [(date(2027, 1, 22), 48, [StrikeRow(740, None, 9.0), StrikeRow(750, None, 9.0)]),     # pays nothing
                   (date(2027, 6, 18), 195, [StrikeRow(740, None, 20.0), StrikeRow(750, None, 26.0)])]
    card = evaluate(t, 100_000, R)
    assert [n["days"] for n in card["notes"]] == [48, 195]
    assert card["notes"][0]["ret"] is None and "No credit" in card["notes"][0]["fails"][0]


def test_note_spread_is_about_five_percent_of_price_wide():
    from scanner.trades import structured_note
    z = find_zones(flat(20, 125) + base_and_departure(20, 125.0) + flat(3, 175, 22))[0]
    rows = [StrikeRow(k, None, p) for k, p in [(105, 0.6), (110, 0.9), (115, 1.3), (117.5, 1.6), (120, 2.0), (125, 3.0)]]
    s = structured_note(rows, 174.55, z, 194, 100_000, R)
    # 5% of $174.55 is $8.73: short 125, long nearest $116.27 -> 117.5
    assert (s.put, s.lp) == (125, 117.5) and s.credit == 1.4


def test_oh_watchlist_file(tmp_path):
    from scanner.scan import read_oh_watchlist
    f = tmp_path / "oh.txt"
    f.write_text("ko\nPLTR\n\nBRK.B\nKO\nnot a ticker\nTOOLONGX\n")
    assert read_oh_watchlist(f) == ["KO", "PLTR", "BRK.B"]
    assert read_oh_watchlist(tmp_path / "missing.txt") == []


def test_any_size_grading_skips_the_account_rules():
    small = evaluate(sofi_input(), 1_000, R)  # $1,000 account: SOFI is far over the position cap
    assert small["status"] == "Over size cap"
    free = evaluate(sofi_input(), None, R)
    assert free["tone"] == "ready"
    assert not any("% of portfolio" in str(c) for c in free["checks"])
    assert any("not checked" in label for _, label, _ in free["checks"])


def test_size_is_your_call_when_limits_are_off():
    from dataclasses import replace
    c = evaluate(sofi_input(), 1_000, replace(R, size_limit=False))  # $1,000 account, far over the 11% cap
    assert c["tone"] == "ready" and c["size"] == "warn"
    cap = next(x for x in c["checks"] if "cap" in x[1])
    assert cap[0] == "warn" and "your call" in cap[1] and "% of portfolio" in cap[2]


def test_notes_come_in_two_groups_around_45_days_and_further_out():
    from scanner.trades import TickerInput, evaluate
    z = find_zones(flat(20, 750) + base_and_departure(20, 750.0) + flat(3, 900, 22))[0]
    t = TickerInput("MU", 900.0, z, date(2026, 12, 5))
    t.note_legs = [(date(2027, 1, 22), 48, [StrikeRow(740, None, 9.0), StrikeRow(750, None, 12.10)]),
                   (date(2027, 6, 18), 195, [StrikeRow(740, None, 20.0), StrikeRow(750, None, 26.0)])]
    card = evaluate(t, 100_000, R)
    near, far = card["sn"]["near"], card["sn"]["far"]
    assert near["kind"] == far["kind"] == "note"
    assert near["days"] == 48 and far["days"] == 195
    assert far["checks"][0][1] == "Long note 180+ days out"
    assert "notes" not in near and "sn" not in near
