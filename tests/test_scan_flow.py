"""The whole scan with tastytrade replaced by a stand-in."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta

from scanner import scan
from scanner.data import Account_, Chain
from tests.test_rules import base_and_departure, flat, rows_for


@dataclass
class FakeStrike:
    strike_price: float


class FakeTasty:
    offline = True

    def __init__(self, session):
        pass

    async def watchlist(self, name):
        return []

    async def prices(self, symbols):
        return {"SOFI": 17.0, "NOZONE": 10.0}

    async def earnings(self, symbols):
        return {}

    async def account(self):
        return Account_(net_liq=50_000, buying_power=20_000)

    async def weekly_candles(self, symbols, weeks):
        return {"SOFI": flat(20, 16) + base_and_departure(20, 16.0) + flat(3, 19, 22),
                "NOZONE": flat(30, 10)}

    async def chain(self, symbol):
        exp = date.today() + timedelta(days=50)
        return Chain([(date.today() + timedelta(days=36), 36), (exp, 50)], {exp: []})

    async def strike_rows(self, strikes, lo, hi, streamer=None, with_greeks=True):
        return rows_for([(16, 2.0, 0.99, 0.6), (17, 1.2, 1.4, 0.5), (18, 0.80, 2.0, 0.42), (19, 0.30, 2.8, 0.25)])


@asynccontextmanager
async def fake_session():
    yield object()


def test_scan_flow(monkeypatch):
    monkeypatch.setattr(scan, "Tasty", FakeTasty)
    monkeypatch.setattr(scan, "open_session", fake_session)
    cfg = scan.load_config()
    cfg["data"] = {"provider": "tastytrade"}
    cfg["scan"]["watchlist_file"] = ""
    cfg["scan"]["oh_watchlist_file"] = "no_such_file.txt"
    cfg["scan"]["watchlist"] = ["sofi", "nozone", "missing"]
    report = asyncio.run(scan.run(cfg))
    assert [c["t"] for c in report["trades"]] == ["SOFI"]
    assert report["portfolio"] == 50_000 and report["buyingPower"] == 20_000
    assert report["trades"][0]["days"] == 50
    assert report["problems"] == ["MISSING: no price or candles"]
    z = report["zones"]["SOFI"]
    assert list(report["zones"]) == ["SOFI"]
    assert z["top"] == report["trades"][0]["zh"] and z["bottom"] == report["trades"][0]["zl"]
    assert z["base"]["day"] in [z["close"]["start"]] or len(z["close"]["c"]) >= 5
    assert z["median"] > 0 and len(z["recent"]["c"]) <= 78


def test_zones_go_to_their_own_file(monkeypatch, tmp_path):
    import json, shutil
    monkeypatch.setattr(scan, "Tasty", FakeTasty)
    monkeypatch.setattr(scan, "open_session", fake_session)
    cfg = scan.load_config()
    cfg["data"] = {"provider": "tastytrade"}
    cfg["scan"]["watchlist_file"] = ""
    cfg["scan"]["oh_watchlist_file"] = "no_such_file.txt"
    cfg["scan"]["watchlist"] = ["sofi"]
    report = asyncio.run(scan.run(cfg))
    shutil.copy(scan.ROOT / "docs" / "index.html", tmp_path / "index.html")
    page = scan.write_report(report, tmp_path).read_text()
    assert "SOFI" in json.loads((tmp_path / "zones.json").read_text())
    assert "zones" not in json.loads((tmp_path / "scan.json").read_text())
    start = page.index('<script id="scan" type="application/json">')
    blob = json.loads(page[page.index(">", start) + 1:page.index("</script>", start)].replace("<\\/", "</"))
    assert "zones" not in blob and blob["trades"][0]["t"] == "SOFI"


def _csv(tmp_path, n=334):
    f = tmp_path / "wl.csv"
    f.write_text("Ticker,Name\n" + "".join(f"T{i:03d},x\n" for i in range(n - 1)) + "AAPL,Apple\n")
    return str(f)


def test_watchlist_file_is_used(monkeypatch, tmp_path):
    monkeypatch.setattr(scan, "Tasty", FakeTasty)
    monkeypatch.setattr(scan, "open_session", fake_session)
    cfg = scan.load_config()
    cfg["data"] = {"provider": "tastytrade"}
    cfg["scan"]["watchlist_file"] = _csv(tmp_path)
    cfg["scan"]["oh_watchlist_file"] = "no_such_file.txt"
    report = asyncio.run(scan.run(cfg))
    assert report["watched"] == 334 and report["watchlistSource"] == cfg["scan"]["watchlist_file"]


def test_oh_watchlist_is_added(monkeypatch, tmp_path):
    monkeypatch.setattr(scan, "Tasty", FakeTasty)
    monkeypatch.setattr(scan, "open_session", fake_session)
    (tmp_path / "oh.txt").write_text("AAPL\nZZZQ\n")
    cfg = scan.load_config()
    cfg["data"] = {"provider": "tastytrade"}
    cfg["scan"]["watchlist_file"] = _csv(tmp_path)
    cfg["scan"]["oh_watchlist_file"] = str(tmp_path / "oh.txt")
    report = asyncio.run(scan.run(cfg))
    assert report["watched"] == 335 and report["ohWatch"] == ["AAPL", "ZZZQ"]
    assert "OH watchlist (2 tickers, 1 not already on it)" in report["watchlistSource"]



def test_no_size_limit(monkeypatch, tmp_path):
    """size_rules = false (Angel's copy): over-size setups are flagged "your call" with the % of the account,
    not held back. The demo file has no account at all."""
    import json, shutil
    monkeypatch.setattr(scan, "Tasty", FakeTasty)
    monkeypatch.setattr(scan, "open_session", fake_session)
    cfg = scan.load_config()
    cfg["data"] = {"provider": "tastytrade"}
    cfg["scan"]["watchlist_file"] = ""
    cfg["scan"]["oh_watchlist_file"] = "no_such_file.txt"
    cfg["scan"]["watchlist"] = ["sofi"]
    cfg["account"]["portfolio_value"] = 100
    cfg["account"]["size_rules"] = True
    limited = asyncio.run(scan.run(cfg))
    free = lambda cards: all("not checked" in l for c in cards for _, l, _ in c["checks"] if "cap" in l or "Max loss" in l)
    assert not free(limited["trades"]) and free(limited["noSizeLimit"])
    cfg["account"]["size_rules"] = False
    report = asyncio.run(scan.run(cfg))
    sizes = [c for t in report["trades"] for c in t["checks"] if "cap" in c[1] or "Max loss" in c[1]]
    assert report["sizeRules"] is False and sizes and all(c[0] != "fail" for c in sizes)
    assert all("% of portfolio" in c[2] for c in sizes)  # the share of the account is always shown
    shutil.copy(scan.ROOT / "docs" / "index.html", tmp_path / "index.html")
    scan.write_report(report, tmp_path)
    assert json.loads((tmp_path / "scan_free.json").read_text())[0]["t"] == "SOFI"
