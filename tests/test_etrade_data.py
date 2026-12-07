"""E*TRADE as the scan's data source, with E*TRADE's answers and the price history replaced by stand-ins."""
import asyncio
from datetime import date, timedelta

import scanner.data_etrade as de
import scanner.etrade as et
from scanner import scan
from tests.test_rules import base_and_departure, flat

EXP = date.today() + timedelta(days=50)
FAR = date.today() + timedelta(days=200)


def chain_pairs():
    pairs = []
    for k, cm, pm, cd, piv in [(16, 2.0, 0.99, 0.6, 0.55), (17, 1.2, 1.4, 0.5, 0.5), (18, 0.80, 2.0, 0.42, 0.48), (19, 0.30, 2.8, 0.25, 0.47),
                               (14, 3.5, 0.40, 0.8, 0.6), (15, 2.7, 0.65, 0.7, 0.58)]:
        pairs.append({"Call": {"strikePrice": k, "bid": cm - 0.05, "ask": cm + 0.05, "OptionGreeks": {"delta": cd, "iv": piv}},
                      "Put": {"strikePrice": k, "bid": pm - 0.05, "ask": pm + 0.05, "OptionGreeks": {"delta": cd - 1, "iv": piv}}})
    return pairs


def fake_get(s, path, **params):
    if path.startswith("/v1/market/quote/"):
        syms = path.split("/")[-1].replace(".json", "").split(",")
        px = {"SOFI": 17.0, "NOZONE": 10.0}
        return {"QuoteResponse": {"QuoteData": [{"Product": {"symbol": x}, "All": {"bid": px[x] - .01, "ask": px[x] + .01,
                "lastTrade": px[x], "nextEarningDate": "01/27/2027" if x == "SOFI" else ""}} for x in syms if x in px]}}
    if path == "/v1/market/optionexpiredate.json":
        return {"OptionExpireDateResponse": {"ExpirationDate": [{"year": d.year, "month": d.month, "day": d.day} for d in (EXP, FAR)]}}
    if path == "/v1/market/optionchains.json":
        return {"OptionChainResponse": {"OptionPair": chain_pairs()}}
    if path == "/v1/accounts/list.json":
        return {"AccountListResponse": {"Accounts": {"Account": [{"accountIdKey": "k", "accountStatus": "ACTIVE"}]}}}
    if path.endswith("/balance.json"):
        return {"BalanceResponse": {"Computed": {"marginBuyingPower": 20000, "RealTimeValues": {"totalAccountValue": 50000}}}}
    raise AssertionError(path)


def setup(monkeypatch):
    monkeypatch.setattr(et, "get", fake_get)
    monkeypatch.setattr(et, "session", lambda: object())
    monkeypatch.setattr(de, "PACE", 0)
    hist = {"SOFI": flat(20, 16) + base_and_departure(20, 16.0) + flat(3, 19, 22), "NOZONE": flat(30, 10)}
    monkeypatch.setattr(de, "alpaca_weekly", lambda syms, weeks: {x: hist.get(x, []) for x in syms})


def test_methods(monkeypatch):
    setup(monkeypatch)
    e = de.Etrade(object())
    assert asyncio.run(e.prices(["SOFI", "NOZONE", "ZZZQ"])) == {"SOFI": 17.0, "NOZONE": 10.0}
    assert asyncio.run(e.earnings(["SOFI"])) == {"SOFI": date(2027, 1, 27)}
    a = asyncio.run(e.account())
    assert (a.net_liq, a.buying_power) == (50000, 20000)
    c = asyncio.run(e.chain("SOFI"))
    assert c.expirations == [(EXP, 50), (FAR, 200)]
    rows = asyncio.run(e.strike_rows(c.strikes[EXP], 15.5, 18.5))
    assert [r.strike for r in rows] == [16, 17, 18]
    assert rows[1].put_mid == 1.4 and rows[1].call_delta == 0.5 and rows[1].put_iv == 0.5 and round(rows[1].put_bid, 2) == 1.35


def test_scan_with_etrade(monkeypatch):
    setup(monkeypatch)
    cfg = scan.load_config()
    cfg.setdefault("data", {})["provider"] = "etrade"
    cfg["scan"]["watchlist_file"] = ""
    cfg["scan"]["oh_watchlist_file"] = "no_such_file.txt"
    cfg["scan"]["watchlist"] = ["sofi", "nozone", "missing"]
    report = asyncio.run(scan.run(cfg))
    assert [c["t"] for c in report["trades"]] == ["SOFI"]
    assert report["netLiq"] == 50000
    assert any("MISSING" in p for p in report["problems"])


class FakeResp:
    def __init__(self, d, code=200):
        self.d, self.status_code = d, code

    def json(self):
        return self.d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(self.status_code)


def test_alpaca_weekly(monkeypatch):
    monkeypatch.setenv("ALPACA_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    monkeypatch.setattr(de.time, "sleep", lambda x: None)
    monday = date.today() - timedelta(days=date.today().weekday())
    def bar(w, c):
        d = monday - timedelta(weeks=w)
        return {"t": f"{d.isoformat()}T04:00:00Z", "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1}
    pages = [{"bars": {"AAPL": [bar(3, 10), bar(2, 11)]}, "next_page_token": "p2"},
             {"bars": {"AAPL": [bar(1, 12), bar(0, 13)], "BRK.B": [bar(1, 400)]}, "next_page_token": None}]
    calls = []
    def get(url, params, headers, timeout):
        calls.append(params)
        assert headers["APCA-API-KEY-ID"] == "k" and params["timeframe"] == "1Week"
        return FakeResp(pages[len(calls) - 1])
    monkeypatch.setattr(de.requests, "get", get)
    out = de.alpaca_weekly(["AAPL", "BRK.B"], 260)
    assert [c.close for c in out["AAPL"]] == [10, 11, 12]          # this week's forming candle dropped
    assert out["BRK.B"][0].day == monday - timedelta(weeks=1)
    assert calls[1]["page_token"] == "p2"


def test_alpaca_needs_keys(monkeypatch):
    monkeypatch.delenv("ALPACA_KEY_ID", raising=False)
    import pytest
    with pytest.raises(RuntimeError, match="ALPACA_KEY_ID"):
        de.alpaca_weekly(["AAPL"], 260)
