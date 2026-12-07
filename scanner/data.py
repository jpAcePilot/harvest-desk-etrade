"""Read everything the scan needs from tastytrade: prices, weekly candles,
earnings dates, account value, option chains, option quotes and greeks.

Signs in with an OAuth personal grant: TT_SECRET (client secret) and
TT_REFRESH (refresh token) environment variables. Read-only: this module
never places, changes or cancels an order.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from tastytrade import Account, DXLinkStreamer, Session
from tastytrade.dxfeed import Candle as DxCandle
from tastytrade.dxfeed import Greeks
from tastytrade.instruments import NestedOptionChain
from tastytrade.market_data import get_market_data_by_type
from tastytrade.metrics import get_market_metrics
from tastytrade.watchlists import PrivateWatchlist

from .trades import StrikeRow
from .witi import Candle


async def _retry(call, tries: int = 4):
    """tastytrade answers 429 Too Many Requests when a scan asks too fast: wait and try again."""
    for i in range(tries):
        try:
            return await call()
        except Exception as e:
            if "429" not in str(e) or i == tries - 1:
                raise
            await asyncio.sleep(2 * 2 ** i)

log = logging.getLogger("harvest")


@dataclass
class Account_:
    net_liq: float | None = None
    buying_power: float | None = None


@dataclass
class Chain:
    expirations: list[tuple[date, int]]
    strikes: dict[date, list] = field(default_factory=dict)  # expiration -> [Strike]


def _f(x) -> float | None:
    return float(x) if x is not None else None


def _chunks(items, n):
    items = list(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


async def _drain(streamer: DXLinkStreamer, cls, quiet: float, limit: float, want: set[str] | None = None):
    """Collect events until none arrive for `quiet` seconds, `limit` seconds pass,
    or (with `want`) every wanted symbol has arrived."""
    out, seen = [], set()
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while loop.time() < end:
        try:
            ev = await asyncio.wait_for(streamer.get_event(cls), timeout=min(quiet, max(0.1, end - loop.time())))
        except asyncio.TimeoutError:
            break
        out.append(ev)
        if want is not None:
            seen.add(ev.event_symbol)
            if want <= seen:
                break
    return out


class Tasty:
    def __init__(self, session: Session):
        self.s = session
        self.watchlist_note = ""

    async def watchlist(self, name: str) -> list[str]:
        """Equity symbols in your tastytrade watchlist `name` (any letter case)."""
        try:
            lists = await PrivateWatchlist.get(self.s)
        except Exception as e:
            log.warning("Couldn't read tastytrade watchlists: %s", e)
            return []
        wl = next((w for w in lists if w.name.strip().lower() == name.strip().lower()), None)
        if wl is None:
            found = ", ".join(w.name for w in lists) or "none"
            self.watchlist_note = f"No tastytrade watchlist named “{name}” (found: {found}); used config.toml"
            log.warning(self.watchlist_note)
            return []
        out = []
        for e in wl.watchlist_entries or []:
            sym = str(e.get("symbol", "")).upper()
            kind = str(e.get("instrument-type", e.get("instrument_type", "Equity")))
            if sym and kind.lower() == "equity" and sym not in out:
                out.append(sym)
        return out

    async def prices(self, symbols: list[str]) -> dict[str, float]:
        out = {}
        for batch in _chunks(symbols, 100):
            for m in await get_market_data_by_type(self.s, equities=batch):
                p = _f(m.mark) or _f(m.mid) or _f(m.last) or _f(m.close)
                if p:
                    out[m.symbol] = p
        return out

    async def earnings(self, symbols: list[str]) -> dict[str, date]:
        out = {}
        for batch in _chunks(symbols, 50):
            for m in await get_market_metrics(self.s, batch):
                if m.earnings and m.earnings.expected_report_date:
                    out[m.symbol] = m.earnings.expected_report_date
        return out

    async def account(self) -> Account_:
        try:
            accounts = await Account.get(self.s)
            if not accounts:
                return Account_()
            nl = bp = 0.0
            for a in accounts:
                b = await a.get_balances(self.s)
                nl += float(b.net_liquidating_value)
                bp += float(b.derivative_buying_power)
            return Account_(net_liq=nl, buying_power=bp)
        except Exception as e:  # account access is optional
            log.warning("Couldn't read account balances: %s", e)
            return Account_()

    async def weekly_candles(self, symbols: list[str], weeks: int) -> dict[str, list[Candle]]:
        """Completed weekly candles only: the week still forming is dropped."""
        start = datetime.now(timezone.utc) - timedelta(weeks=weeks + 4)
        this_monday = date.today() - timedelta(days=date.today().weekday())
        raw: dict[str, dict[int, DxCandle]] = {s: {} for s in symbols}
        for batch in _chunks(symbols, 40):  # a few hundred weeks each; batches keep the feed steady
            async with DXLinkStreamer(self.s) as st:
                await st.subscribe_candle(batch, "1w", start_time=start)
                for ev in await _drain(st, DxCandle, quiet=4.0, limit=30.0 + 3 * len(batch)):
                    sym = ev.event_symbol.split("{")[0]
                    if sym in raw and ev.open and ev.close:
                        raw[sym][ev.time] = ev
        out = {}
        for sym, by_time in raw.items():
            rows = []
            for t in sorted(by_time):
                ev = by_time[t]
                day = datetime.fromtimestamp(t / 1000, timezone.utc).date()
                if day >= this_monday:
                    continue
                rows.append(Candle(day, float(ev.open), float(ev.high), float(ev.low), float(ev.close)))
            out[sym] = rows
            log.info("%s: %d weekly candles", sym, len(rows))
        return out

    async def chain(self, symbol: str) -> Chain | None:
        chains = await _retry(lambda: NestedOptionChain.get(self.s, symbol))
        if not chains:
            return None
        c = next((x for x in chains if x.root_symbol == symbol), chains[0])
        exps = [(e.expiration_date, e.days_to_expiration) for e in c.expirations]
        return Chain(exps, {e.expiration_date: e.strikes for e in c.expirations})

    async def strike_rows(self, strikes: list, lo: float, hi: float,
                          streamer: DXLinkStreamer | None = None, with_greeks: bool = True) -> list[StrikeRow]:
        """Mid prices, call deltas and put IVs for strikes between lo and hi."""
        near = [s for s in strikes if lo <= float(s.strike_price) <= hi]
        occ = [x for s in near for x in (s.call, s.put)]
        mids: dict[str, float] = {}
        quotes: dict[str, tuple[float, float]] = {}
        for batch in _chunks(occ, 100):
            for m in await _retry(lambda: get_market_data_by_type(self.s, options=batch)):
                bid, ask = _f(m.bid), _f(m.ask)
                if bid is not None and ask is not None and ask > 0:
                    quotes[m.symbol] = (bid, ask)
                    mids[m.symbol] = round((bid + ask) / 2, 2)
                elif _f(m.mid):
                    mids[m.symbol] = round(float(m.mid), 2)
        greeks: dict[str, Greeks] = {}
        stream_syms = [x for s in near for x in (s.call_streamer_symbol, s.put_streamer_symbol)] if with_greeks else []
        if stream_syms:
            async def collect(st):
                await st.subscribe(Greeks, stream_syms)
                try:
                    for g in await _drain(st, Greeks, quiet=3.0, limit=15.0, want=set(stream_syms)):
                        if g.event_symbol in stream_syms:
                            greeks[g.event_symbol] = g
                finally:
                    await st.unsubscribe(Greeks, stream_syms)
            if streamer is not None:
                await collect(streamer)
            else:
                async with DXLinkStreamer(self.s) as st:
                    await collect(st)
        rows = []
        for s in near:
            cg, pg = greeks.get(s.call_streamer_symbol), greeks.get(s.put_streamer_symbol)
            rows.append(StrikeRow(
                strike=float(s.strike_price),
                call_mid=mids.get(s.call), put_mid=mids.get(s.put),
                call_delta=_f(cg.delta) if cg else None,
                put_iv=_f(pg.volatility) if pg else None,
                put_bid=quotes.get(s.put, (None, None))[0],
                put_ask=quotes.get(s.put, (None, None))[1],
            ))
        return rows


def open_session() -> Session:
    return Session()  # reads TT_SECRET and TT_REFRESH
