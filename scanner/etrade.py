"""Your E*TRADE option trades with the 21-day playbook to-dos, read in the cloud (read-only).

E*TRADE needs a fresh approval every day (its tokens end at midnight Eastern), so there are three steps:
  start   ask E*TRADE for an approval link; you open it on your phone and approve
  finish  trade the code E*TRADE shows you for today's access, then read your accounts
  fetch   read your accounts again with today's access (no approval needed until midnight Eastern)

Today's access is kept only encrypted (with a key made from your E*TRADE API secret, which lives in
GitHub's secrets), so the stored file is useless outside this job. Only GET requests are ever sent:
nothing here can place, change or cancel an order.

Needs repository secrets ETRADE_KEY and ETRADE_SECRET (your E*TRADE API consumer key and secret).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import sys
from urllib.parse import quote
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .positions import Acct, Leg, build_text

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "etrade_state.bin"        # encrypted; carried between runs as a 1-day GitHub artifact
OUT = ROOT / "etrade_out.json"
API = "https://api.etrade.com"
AUTHORIZE = "https://us.etrade.com/e/t/etws/authorize?key={key}&token={token}"
TITLE = "🏦 E*TRADE positions & to-dos"
log = logging.getLogger("etrade")


# ---------------------------------------------------------------- encrypted state

def _box():
    from cryptography.fernet import Fernet
    secret = os.environ["ETRADE_SECRET"].encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"harvest-desk-etrade-state:" + secret).digest()))


def save_state(d: dict) -> None:
    STATE.write_bytes(_box().encrypt(json.dumps(d).encode()))


def load_state() -> dict:
    try:
        return json.loads(_box().decrypt(STATE.read_bytes()))
    except Exception:
        return {}


# ---------------------------------------------------------------- OAuth (GET only)

def _oauth(**kw):
    from requests_oauthlib import OAuth1Session
    return OAuth1Session(os.environ["ETRADE_KEY"], client_secret=os.environ["ETRADE_SECRET"], **kw)


def start() -> dict:
    s = _oauth(callback_uri="oob")
    t = s.fetch_request_token(API + "/oauth/request_token")
    save_state({"rt": t["oauth_token"], "rts": t["oauth_token_secret"], "at": datetime.now(timezone.utc).isoformat()})
    return {"status": "approve", "url": AUTHORIZE.format(key=quote(os.environ["ETRADE_KEY"], safe=""), token=quote(t["oauth_token"], safe=""))}


def finish(code: str) -> None:
    st = load_state()
    if not st.get("rt"):
        raise RuntimeError("No approval was started, or it expired. Tap Approve E*TRADE again.")
    s = _oauth(resource_owner_key=st["rt"], resource_owner_secret=st["rts"], verifier=code.strip())
    t = s.fetch_access_token(API + "/oauth/access_token")
    save_state({"tok": t["oauth_token"], "sec": t["oauth_token_secret"], "day": _et_day()})


def _et_day() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()


def session():
    st = load_state()
    if not st.get("tok") or st.get("day") != _et_day():
        raise PermissionError("E*TRADE needs today's approval. Tap Approve E*TRADE.")
    s = _oauth(resource_owner_key=st["tok"], resource_owner_secret=st["sec"])
    s.get(API + "/oauth/renew_access_token")          # keeps it alive after 2 idle hours (a GET)
    return s


def get(s, path: str, **params) -> dict:
    r = s.get(API + path, params=params, headers={"Accept": "application/json"}, timeout=30)
    if r.status_code == 401:
        raise PermissionError("E*TRADE needs today's approval. Tap Approve E*TRADE.")
    r.raise_for_status()
    return r.json() if r.content else {}


# ---------------------------------------------------------------- reading accounts

def _list(x):
    return x if isinstance(x, list) else [x] if x else []


def parse_account(info: dict, balance: dict, portfolio: dict) -> Acct:
    a = Acct(number=str(info.get("accountId", "")), nickname=(info.get("accountDesc") or info.get("accountName") or "").strip())
    comp = (balance.get("BalanceResponse") or {}).get("Computed") or {}
    rt = comp.get("RealTimeValues") or {}
    a.net_liq = rt.get("totalAccountValue")
    a.bp = comp.get("cashAvailableForInvestment", comp.get("cashBuyingPower"))
    for ap in _list((portfolio.get("PortfolioResponse") or {}).get("AccountPortfolio")):
        for p in _list(ap.get("Position")):
            prod = p.get("Product") or {}
            qty = int(float(p.get("quantity") or 0)) * (-1 if str(p.get("positionType", "")).upper() == "SHORT" else 1)
            gain = float(p.get("totalGain") or 0)
            if prod.get("securityType") == "OPTN":
                exp = date(int(prod["expiryYear"]), int(prod["expiryMonth"]), int(prod["expiryDay"]))
                a.legs.append(Leg(str(prod.get("symbol", "")).upper(), exp, "P" if str(prod.get("callPut", "")).upper().startswith("P") else "C",
                                  float(prod.get("strikePrice") or 0), qty, gain))
            elif prod.get("securityType") == "EQ":
                a.shares.append((str(prod.get("symbol", "")).upper(), gain))
    return a


def text_for(accts: list[Acct], today: date) -> str:
    txt = build_text(accts, today, {})
    # E*TRADE wording on the account line, as Jarvis shows it
    return txt.replace(" · Net liq ", " · Account value ").replace(" · Option buying power ", " · Cash available ")


def fetch_balances(s) -> list[tuple[float | None, float | None]]:
    """(account value, buying power for options) for each active account: used to size trades."""
    out = []
    for info in _list(((get(s, "/v1/accounts/list.json").get("AccountListResponse") or {}).get("Accounts") or {}).get("Account")):
        if str(info.get("accountStatus", "ACTIVE")).upper() != "ACTIVE":
            continue
        bal = get(s, f"/v1/accounts/{info['accountIdKey']}/balance.json", instType=info.get("institutionType", "BROKERAGE"), realTimeNAV="true")
        comp = (bal.get("BalanceResponse") or {}).get("Computed") or {}
        rt = comp.get("RealTimeValues") or {}
        bp = comp.get("marginBuyingPower") or comp.get("cashBuyingPower") or comp.get("cashAvailableForInvestment")
        out.append((rt.get("totalAccountValue"), bp))
    return out


def fetch(s) -> list[Acct]:
    out = []
    for info in _list(((get(s, "/v1/accounts/list.json").get("AccountListResponse") or {}).get("Accounts") or {}).get("Account")):
        if str(info.get("accountStatus", "ACTIVE")).upper() != "ACTIVE":
            continue
        key = info["accountIdKey"]
        bal = get(s, f"/v1/accounts/{key}/balance.json", instType=info.get("institutionType", "BROKERAGE"), realTimeNAV="true")
        pf = get(s, f"/v1/accounts/{key}/portfolio.json", count=200)
        out.append(parse_account(info, bal, pf))
    return out


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    step = (sys.argv[1] if len(sys.argv) > 1 else "fetch").lower()
    res: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    sec = {"key": "etrade", "title": TITLE, "text": "", "error": ""}
    try:
        if not os.environ.get("ETRADE_KEY") or not os.environ.get("ETRADE_SECRET"):
            raise PermissionError("E*TRADE isn't set up in the cloud yet: the ETRADE_KEY and ETRADE_SECRET secrets are missing.")
        if step == "start":
            res.update(start())
        else:
            if step == "finish":
                finish(os.environ.get("ETRADE_CODE", ""))
            today = (datetime.now(timezone.utc) - timedelta(hours=8)).date()
            sec["text"] = text_for(fetch(session()), today)
            res["status"] = "ok"
    except PermissionError as e:
        sec["error"], res["status"] = "Couldn't get this part: " + str(e), "needs_approval"
    except Exception as e:
        log.exception("etrade failed")
        msg = str(e).split("\n")[0][:160]
        sec["error"], res["status"] = "Couldn't get this part: E*TRADE didn't answer (" + msg + ")", "error"
    if step != "start" or res.get("status") != "approve":
        res["sections"] = [sec]
    OUT.write_text(json.dumps(res))
    print("etrade", step, res.get("status"))


if __name__ == "__main__":
    main()
