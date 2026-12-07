import re
from datetime import date

from scanner.positions import Acct, Leg, build_text, label, parse_occ

TODAY = date(2026, 12, 1)
TRADE_RE = re.compile(r"^(🔴 |🟡 )?\*\*(.+?) · (.+?)\*\* · P&L (.+)$")   # same as the page


def test_occ():
    assert parse_occ("SOFI  261218P00014000") == ("SOFI", date(2026, 12, 18), "P", 14.0)
    assert parse_occ("BB    261231C00008500")[3] == 8.5
    assert parse_occ("SOFI") is None


def test_labels():
    gh = [Leg("X", TODAY, "P", 14, -1, 0), Leg("X", TODAY, "C", 14, -1, 0), Leg("X", TODAY, "C", 15, 1, 0)]
    dh = [Leg("X", TODAY, "P", 14, -1, 0), Leg("X", TODAY, "C", 15, -1, 0), Leg("X", TODAY, "C", 16, 1, 0)]
    sn = [Leg("X", TODAY, "P", 14, -1, 0), Leg("X", TODAY, "P", 12, 1, 0)]
    assert label(gh) == "Great Harvest" and label(dh) == "Double Harvest"
    assert label(sn) == "Structured Note" and label(gh[:1]) == "Harvest put"


def test_text_matches_page_format():
    a = Acct("5WX12345", "Individual", 3233.4, 2199.0, legs=[
        Leg("SOFI", date(2026, 12, 18), "P", 14, -1, -30), Leg("SOFI", date(2026, 12, 18), "C", 14, -1, -20),
        Leg("SOFI", date(2026, 12, 18), "C", 15, 1, 8),
        Leg("HPQ", date(2027, 1, 15), "P", 29, -1, 138)], shares=[("KO", 1200.0)])
    txt = build_text([a], TODAY, {"HPQ": date(2027, 1, 5)})
    lines = txt.split("\n")
    assert lines[0] == "**Individual …2345** · Net liq **$3,233** · Option buying power $2,199"
    trades = [TRADE_RE.match(l) for l in lines if TRADE_RE.match(l)]
    assert [(m[1], m[2], m[3], m[4]) for m in trades] == [
        ("🔴 ", "SOFI", "Great Harvest", "-$42"), ("🟡 ", "HPQ", "Harvest put", "+$138")]
    assert "• Short $14 put · Fri Dec 18 (17 days)" in lines
    assert "• Call spread 14/15 · Fri Dec 18 (17 days)" in lines
    assert "→ At/under 21 days — playbook: roll only the put" in lines
    assert "• 21-day point: Fri Dec 25 (in 24 days)" in lines
    assert "→ Earnings Tue Jan 5 '27 — before this trade expires" in lines
    assert lines[-1] == "**Shares (no options):** KO +$1,200"


def test_etrade_parse():
    from scanner.etrade import parse_account, text_for
    info = {"accountId": "80009876", "accountIdKey": "k", "accountDesc": "Equity Assets", "accountStatus": "ACTIVE"}
    bal = {"BalanceResponse": {"Computed": {"cashAvailableForInvestment": 677.2, "RealTimeValues": {"totalAccountValue": 4026.4}}}}
    pf = {"PortfolioResponse": {"AccountPortfolio": [{"Position": [
        {"Product": {"symbol": "BB", "securityType": "OPTN", "callPut": "PUT", "expiryYear": 2026, "expiryMonth": 12,
                     "expiryDay": 31, "strikePrice": 8}, "quantity": 1, "positionType": "SHORT", "totalGain": 16},
        {"Product": {"symbol": "F", "securityType": "EQ"}, "quantity": 100, "positionType": "LONG", "totalGain": -30}]}]}}
    a = parse_account(info, bal, pf)
    assert a.net_liq == 4026.4 and a.bp == 677.2 and a.legs[0].qty == -1 and a.shares == [("F", -30.0)]
    lines = [x for x in text_for([a], TODAY).split("\n") if x]
    assert lines[0] == "**Equity Assets …9876** · Account value **$4,026** · Cash available $677"
    assert lines[1] == "**BB · Harvest put** · P&L +$16"


def test_etrade_state_is_encrypted(tmp_path, monkeypatch):
    import scanner.etrade as et
    monkeypatch.setenv("ETRADE_SECRET", "s3cret")
    monkeypatch.setattr(et, "STATE", tmp_path / "st.bin")
    et.save_state({"tok": "abc", "sec": "xyz", "day": "2026-12-01"})
    assert b"abc" not in (tmp_path / "st.bin").read_bytes()
    assert et.load_state()["tok"] == "abc"
    monkeypatch.setenv("ETRADE_SECRET", "other")
    assert et.load_state() == {}


def test_sealed_reply_round_trip():
    from scanner.sealed import new_key, seal, unseal
    priv, pub = new_key()
    box = seal(pub, b'{"a": 1}')
    assert b'"a"' not in box.encode() and unseal(priv, box) == b'{"a": 1}'
    other, _ = new_key()
    import pytest
    with pytest.raises(Exception):
        unseal(other, box)
