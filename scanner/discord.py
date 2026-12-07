"""Post the morning summary to a Discord channel through a webhook."""
from __future__ import annotations

import json
import urllib.request

COLORS = {"ready": 0x3FB950, "verify": 0x6CB6FF, "watch": 0xE3A13B, "blocked": 0xFF7B72}


def _legs(c: dict) -> str:
    if c.get("put") is None:
        return "not priced"
    if c["kind"] == "note":
        return f"−{c['put']:g}P +{c['lp']:g}P"
    return f"−{c['put']:g}P −{c['cs']:g}C +{c['cl']:g}C"


def zone_gap(c: dict) -> float:
    """How far price sits above the zone top, in %; 0 inside the zone, negative below it."""
    if c["p"] > c["zh"]:
        return (c["p"] - c["zh"]) / c["zh"] * 100
    if c["p"] >= c["zl"]:
        return 0.0
    return (c["p"] - c["zl"]) / c["zl"] * 100


def where(c: dict) -> str:
    g = zone_gap(c)
    return "in the zone" if g == 0 else f"{g:.1f}% above zone" if g > 0 else f"{-g:.1f}% below zone"


def blocker(c: dict) -> str:
    for s, label, detail in c.get("checks", []):
        if s == "fail":
            return f"✕ {label} ({detail.split(', ')[0]})"
    return c["status"]


def build_message(cards: list[dict], watched: int, scanned_at: str, link: str | None) -> dict:
    by = {k: [c for c in cards if c["tone"] == k] for k in COLORS}
    head = (f"Morning scan {scanned_at}: **{len(by['ready'])} Ready** · {len(by['verify'])} to verify · "
            f"{watched} watched")
    embeds = []
    for c in (by["ready"] + by["verify"])[:8]:  # 8 cards + 2 summaries = the 10-embed limit
        cb = f"${c['put'] - c['credit']:.2f}" if c["kind"] != "note" else f"{(c['p'] - c['put']) / c['p'] * 100:.1f}% protection"
        marks = " ".join(("✓ " if s == "ok" else "! " if s == "warn" else "✕ ") + label.split(" (")[0]
                         for s, label, _ in c.get("checks", []) if s != "ok")
        embeds.append({
            "title": f"{c['t']} · {c['s']} · ${c['p']:.2f}",
            "url": f"{link}#trade-{c['t'].lower()}" if link else None,
            "color": COLORS[c["tone"]],
            "description": f"**{c['status'].upper()} · SCORE {c['score']}**" + (f"\n{marks}" if marks else ""),
            "fields": [
                {"name": "Trade", "value": _legs(c), "inline": True},
                {"name": "Expires", "value": f"{c['exp']} · {c['days']}d", "inline": True},
                {"name": "Credit", "value": f"${c['credit'] * 100:,.0f}", "inline": True},
                {"name": "WITI zone", "value": f"${c['zl']:.2f}–${c['zh']:.2f}", "inline": True},
                {"name": "Cost basis" if c["kind"] != "note" else "Protection", "value": cb, "inline": True},
                {"name": "Return/yr", "value": f"{c['ret']}%", "inline": True},
            ],
        })
    close = by["watch"] + by["blocked"]
    priced = sorted((c for c in close if c.get("ret") is not None), key=lambda c: -c["ret"])
    unpriced = sorted((c for c in close if c.get("ret") is None), key=zone_gap)
    if priced:
        lines = [f"**{c['t']}** · {c['s']} · **{c['ret']}%/yr** · {where(c)}\n   ↳ {blocker(c)}" for c in priced[:8]]
        counts = {}
        for c in close:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
        lines.append("\nHeld back by: " + " · ".join(f"{n} {k.lower()}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])))
        embeds.append({"title": f"Best of the rest · {len(priced)} priced, not ready", "color": COLORS["watch"],
                       "description": "\n".join(lines)})
    if unpriced:
        lines = [f"**{c['t']}** · {where(c)}" for c in unpriced[:10]]
        more = len(close) - min(len(priced), 8) - min(len(unpriced), 10)
        if more > 0:
            lines.append(f"\n+{more} more in Harvest Desk" + (f": {link}" if link else ""))
        embeds.append({"title": f"Nearest WITI zones · no trade priced yet ({len(unpriced)})", "color": COLORS["verify"],
                       "description": "\n".join(lines)})
    for e in embeds:
        if e.get("url") is None:
            e.pop("url", None)
    return {"username": "OH WITI Bot", "content": head, "embeds": embeds[:10],
            "allowed_mentions": {"parse": []}}


def post(webhook_url: str, message: dict) -> None:
    req = urllib.request.Request(webhook_url, data=json.dumps(message).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "harvest-desk"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()
