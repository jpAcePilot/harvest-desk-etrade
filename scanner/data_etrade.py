"""Market data from E*TRADE (quotes, earnings dates, option chains with Greeks, balances) plus weekly price
history from Alpaca's free market data (E*TRADE's API has none), for people who scan with E*TRADE instead of
tastytrade. Same methods as data.Tasty, so the scan runs unchanged.

E*TRADE access comes from today's approval (see etrade.py): the scan can't run until it's approved for the
day. Only GET requests are sent: nothing here can place, change or cancel an order.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import requests

from .trades import StrikeRow
from .witi import Candle

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
PACE = 0.22          # seconds between E*TRADE market calls (stays under its rate limit)


def _f(x) -> float | None:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _list(x):
    return x if isinstance(x, list) else [x] if x else []


def _chunks(items, n):
    for i in range(0, len(items), n):
        yield items[i:i + n]


@dataclass
class Account_:
    net_liq: float | None = None
    buying_power: float | None = None


@dataclass
class Strike:
    """One strike of one expiration, with its call and put quotes and Greeks."""
    strike_price: float
    call: dict = field(default_factory=dict)
    put: dict = field(default_factory=dict)


@dataclass
class Chain:
    expirations: list          # [(date, days to expiration)]
    strikes: "LazyStrikes"


class LazyStrikes(dict):
    """chain.strikes[expiration]: fetched from E*TRADE the first time it's asked for."""

    def __init__(self, et: "Etrade", symbol: str):
        super().__init__()
        self.et, self.symbol = et, symbol

    def __missing__(self, exp: date):
        rows = self.et._chain_for(self.symbol, exp)
        self[exp] = rows
        return rows


# ---------------------------------------------------------------- weekly price history (Alpaca, free plan)

ALPACA = "https://data.alpaca.markets/v2/stocks/bars"


def alpaca_weekly(symbols: list[str], weeks: int) -> dict[str, list[Candle]]:
    """Completed weekly candles (split-adjusted, oldest first) for many tickers at once, from Alpaca's free
    market data. Needs ALPACA_KEY_ID and ALPACA_SECRET_KEY (a free Alpaca account; no money needed)."""
    import os
    key, sec = os.environ.get("ALPACA_KEY_ID", ""), os.environ.get("ALPACA_SECRET_KEY", "")
    if not key or not sec:
        raise RuntimeError("Price history isn't set up: the ALPACA_KEY_ID and ALPACA_SECRET_KEY secrets are missing.")
    head = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": sec, "Accept": "application/json"}
    now = datetime.now(timezone.utc)
    start = (now - timedelta(weeks=weeks + 6)).strftime("%Y-%m-%dT00:00:00Z")
    end = (now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")   # the free plan's full feed is 15 min delayed
    this_monday = date.today() - timedelta(days=date.today().weekday())
    raw: dict[str, dict[date, Candle]] = {s: {} for s in symbols}
    for batch in _chunks(symbols, 30):
        token = None
        while True:
            params = {"symbols": ",".join(batch), "timeframe": "1Week", "start": start, "end": end, "limit": 10000,
                      "adjustment": "split", "feed": "sip"}
            if token:
                params["page_token"] = token
            for attempt in range(4):
                r = requests.get(ALPACA, params=params, headers=head, timeout=30)
                if r.status_code == 429 or r.status_code >= 500:
                    time.sleep(3 * (attempt + 1))
                    continue
                break
            if r.status_code in (401, 403):
                raise RuntimeError("Alpaca didn't accept the ALPACA_KEY_ID / ALPACA_SECRET_KEY secrets.")
            r.raise_for_status()
            d = r.json()
            for sym, bars in (d.get("bars") or {}).items():
                for b in bars or []:
                    try:
                        day = datetime.fromisoformat(str(b["t"]).replace("Z", "+00:00")).date()
                        o, h, l, c = float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    day -= timedelta(days=day.weekday())
                    if day < this_monday and sym in raw:
                        raw[sym][day] = Candle(day, o, h, l, c)
            token = d.get("next_page_token")
            if not token:
                break
            time.sleep(0.4)
        time.sleep(0.4)
    return {s: [by[d] for d in sorted(by)][-(weeks + 4):] for s, by in raw.items()}


# ---------------------------------------------------------------- E*TRADE

class Etrade:
    streams = False          # no live Greeks stream: E*TRADE's chains already include delta and IV
    watchlist_note = ""

    def __init__(self, session):
        self.s = session
        self._last = 0.0

    def _get(self, path: str, **params) -> dict:
        from . import etrade
        wait = PACE - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(4):
            self._last = time.monotonic()
            try:
                return etrade.get(self.s, path, **params)
            except PermissionError:
                raise
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else 0
                if code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise
            except requests.RequestException:
                if attempt == 3:
                    raise
            time.sleep(1.5 * (attempt + 1))
        return {}

    async def watchlist(self, name: str) -> list[str]:
        return []            # E*TRADE's API has no watchlists: the scan uses watchlist.csv / oh_watchlist.txt

    def _quotes(self, symbols: list[str]) -> dict[str, dict]:
        out = {}
        for batch in _chunks(symbols, 25):
            try:
                d = self._get("/v1/market/quote/" + ",".join(batch) + ".json", detailFlag="ALL")
            except PermissionError:
                raise
            except Exception as e:
                log.warning("quotes %s…: %s", batch[0], e)
                continue
            for q in _list((d.get("QuoteResponse") or {}).get("QuoteData")):
                sym = str((q.get("Product") or {}).get("symbol", "")).upper()
                if sym:
                    out[sym] = q.get("All") or {}
        return out

    async def prices(self, symbols: list[str]) -> dict[str, float]:
        self._q = await asyncio.to_thread(self._quotes, symbols)
        out = {}
        for sym, a in self._q.items():
            bid, ask = _f(a.get("bid")), _f(a.get("ask"))
            p = (round((bid + ask) / 2, 2) if bid and ask and ask >= bid else None) or _f(a.get("lastTrade")) \
                or _f(a.get("previousClose"))
            if p:
                out[sym] = p
        return out

    async def earnings(self, symbols: list[str]) -> dict[str, date]:
        q = getattr(self, "_q", None) or await asyncio.to_thread(self._quotes, symbols)
        out = {}
        for sym, a in q.items():
            raw = str(a.get("nextEarningDate") or "").strip()
            for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
                try:
                    out[sym] = datetime.strptime(raw, fmt).date()
                    break
                except ValueError:
                    pass
        return out

    async def account(self) -> Account_:
        from . import etrade
        try:
            accts = await asyncio.to_thread(etrade.fetch_balances, self.s)
            nl = sum(a[0] or 0 for a in accts)
            bp = sum(a[1] or 0 for a in accts)
            return Account_(net_liq=nl or None, buying_power=bp or None)
        except Exception as e:
            log.warning("Couldn't read E*TRADE balances: %s", e)
            return Account_()

    async def weekly_candles(self, symbols: list[str], weeks: int) -> dict[str, list[Candle]]:
        out = await asyncio.to_thread(alpaca_weekly, symbols, weeks)
        for sym in symbols:
            log.info("%s: %d weekly candles", sym, len(out.get(sym, [])))
        return out

    async def chain(self, symbol: str) -> Chain | None:
        d = await asyncio.to_thread(self._get, "/v1/market/optionexpiredate.json", symbol=symbol, expiryType="ALL")
        today = date.today()
        exps = []
        for e in _list((d.get("OptionExpireDateResponse") or {}).get("ExpirationDate")):
            try:
                day = date(int(e["year"]), int(e["month"]), int(e["day"]))
            except (KeyError, ValueError, TypeError):
                continue
            if day >= today and (day, (day - today).days) not in exps:
                exps.append((day, (day - today).days))
        if not exps:
            return None
        exps.sort()
        return Chain(exps, LazyStrikes(self, symbol))

    def _chain_for(self, symbol: str, exp: date) -> list[Strike]:
        d = self._get("/v1/market/optionchains.json", symbol=symbol, expiryYear=exp.year, expiryMonth=exp.month,
                      expiryDay=exp.day, chainType="CALLPUT", includeWeekly="true", skipAdjusted="true",
                      priceType="ALL")
        by: dict[float, Strike] = {}
        for pair in _list((d.get("OptionChainResponse") or {}).get("OptionPair")):
            for side in ("Call", "Put"):
                o = pair.get(side)
                if not o:
                    continue
                k = _f(o.get("strikePrice"))
                if k is None:
                    continue
                g = o.get("OptionGreeks") or {}
                q = {"bid": _f(o.get("bid")), "ask": _f(o.get("ask")), "delta": _f(g.get("delta")), "iv": _f(g.get("iv"))}
                st = by.setdefault(k, Strike(k))
                if side == "Call":
                    st.call = q
                else:
                    st.put = q
        return [by[k] for k in sorted(by)]

    async def strike_rows(self, strikes: list, lo: float, hi: float, streamer=None, with_greeks: bool = True) -> list[StrikeRow]:
        rows = []
        for s in strikes:
            if not lo <= s.strike_price <= hi:
                continue
            c, p = s.call, s.put

            def mid(q):
                b, a = q.get("bid"), q.get("ask")
                return round((b + a) / 2, 2) if b is not None and a is not None and a > 0 else None
            pb, pa = p.get("bid"), p.get("ask")
            iv = p.get("iv")
            if iv is not None and iv > 3:          # some feeds give percent; the scan wants a fraction
                iv = iv / 100
            rows.append(StrikeRow(strike=s.strike_price, call_mid=mid(c), put_mid=mid(p),
                                  call_delta=c.get("delta") if with_greeks else None,
                                  put_iv=iv if with_greeks else None,
                                  put_bid=pb if pa is not None and pa > 0 else None,
                                  put_ask=pa if pa is not None and pa > 0 else None))
        return rows


@asynccontextmanager
async def open_etrade():
    from . import etrade
    yield etrade.session()
