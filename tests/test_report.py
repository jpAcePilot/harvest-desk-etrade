import json
import shutil
from datetime import date

from scanner import discord
from scanner.scan import ROOT, write_report
from scanner.trades import Rules, evaluate
from tests.test_rules import sofi_input


def fake_report():
    cards = [evaluate(sofi_input(), 100_000, Rules()),
             evaluate(sofi_input(symbol="CAVA", earnings=date(2026, 12, 9)), 100_000, Rules()),
             evaluate(sofi_input(symbol="AAPL", price=19.5), 100_000, Rules())]
    return {"scannedAt": "2026-12-04T06:01", "scannedLabel": "6:01 AM · Fri Dec 4", "watched": 14,
            "netLiq": 100_000, "buyingPower": 41_250, "portfolio": 100_000, "rules": {"harvest_max_position_pct": 11},
            "problems": [], "trades": cards}


def test_report_embeds_into_page(tmp_path):
    shutil.copy(ROOT / "docs" / "index.html", tmp_path / "index.html")
    page = write_report(fake_report(), tmp_path).read_text()
    blob = page.split('<script id="scan" type="application/json">')[1].split("</script>")[0]
    assert json.loads(blob)["trades"][0]["t"] == "SOFI"
    assert json.loads((tmp_path / "scan.json").read_text())["watched"] == 14


def test_discord_message_shape():
    r = fake_report()
    msg = discord.build_message(r["trades"], r["watched"], r["scannedLabel"], "https://example.test/desk")
    assert "1 Ready" in msg["content"]
    assert msg["embeds"][0]["title"].startswith("SOFI")
    assert msg["embeds"][0]["url"].endswith("#trade-sofi")
    rest = " ".join(e["description"] for e in msg["embeds"][1:])
    assert "CAVA" in rest
    assert all(len(e["description"]) < 4096 for e in msg["embeds"])
    assert len(json.dumps(msg)) < 6000  # Discord's embed size limit


def test_discord_zone_wording():
    c = {"p": 70.0, "zl": 69.0, "zh": 77.0}
    assert discord.where(c) == "in the zone"
    assert discord.where({**c, "p": 80.85}) == "5.0% above zone"
    assert discord.where({**c, "p": 65.55}) == "5.0% below zone"
    assert discord.blocker({"status": "Over size cap", "checks": [["fail", "Fits your 11% position cap", "about $59,800 if assigned, 1723.6% of portfolio"]]}) \
        == "✕ Fits your 11% position cap (about $59,800 if assigned)"
