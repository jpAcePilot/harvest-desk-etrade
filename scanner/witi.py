"""Find WITI demand zones on completed weekly candles.

Rules (Option Harvest cheat sheet):
- Weekly chart, completed candles only.
- Base candle: upper and lower wicks both longer than its body. Red or green.
- Departure candle: the next candle, a large-bodied explosive green candle
  that closes well above the base.
- WITI box: from the top of the base body down to the lowest wick of the
  base + departure pair.
- Price action zone: top of the base body up to the tip of the base's upper wick.
- Tested and held: a later wick dips into the box but stays above its bottom.
- Invalidated: any later wick below the bottom, even if the candle closes back inside.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from statistics import median


@dataclass(frozen=True)
class Candle:
    day: date  # start of the week
    open: float
    high: float
    low: float
    close: float

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def body_top(self) -> float:
        return max(self.open, self.close)

    @property
    def body_bottom(self) -> float:
        return min(self.open, self.close)

    @property
    def upper_wick(self) -> float:
        return self.high - self.body_top

    @property
    def lower_wick(self) -> float:
        return self.body_bottom - self.low


@dataclass
class Zone:
    base: Candle
    departure: Candle
    top: float
    bottom: float
    pa_top: float  # price action zone runs top -> pa_top
    strong_departure: bool
    tests: list[date] = field(default_factory=list)
    invalidated_on: date | None = None
    median_body: float = 0.0  # typical weekly body before the departure

    @property
    def valid(self) -> bool:
        return self.invalidated_on is None

    def contains(self, price: float) -> bool:
        return self.bottom <= price <= self.top


def is_base(c: Candle) -> bool:
    return c.upper_wick > c.body and c.lower_wick > c.body


def find_zones(candles: list[Candle], *, lookback_weeks: int = 260,
               departure_body_vs_median: float = 1.5,
               strong_departure_vs_median: float = 2.5) -> list[Zone]:
    """All base+departure zones in the lookback window, oldest first, with
    their tested/invalidated history filled in. `candles` must be completed
    weekly candles in date order."""
    if len(candles) < 3:
        return []
    start = max(0, len(candles) - lookback_weeks)
    zones: list[Zone] = []
    for i in range(start, len(candles) - 1):
        base, dep = candles[i], candles[i + 1]
        if not is_base(base) or dep.close <= dep.open:
            continue
        prior = [c.body for c in candles[max(0, i - 20):i + 1] if c.body > 0]
        typical = median(prior) if prior else base.body
        if typical <= 0 or dep.body < departure_body_vs_median * typical:
            continue
        if dep.close <= base.high:  # must close well above the base
            continue
        zone = Zone(base=base, departure=dep, top=base.body_top,
                    bottom=min(base.low, dep.low), pa_top=base.high,
                    strong_departure=dep.body >= strong_departure_vs_median * typical,
                    median_body=typical)
        for later in candles[i + 2:]:
            if later.low < zone.bottom:
                zone.invalidated_on = later.day
                break
            if later.low <= zone.top:
                zone.tests.append(later.day)
        zones.append(zone)
    return zones


def best_zone(zones: list[Zone], price: float) -> Zone | None:
    """The nearest valid zone at or below price (price inside it counts)."""
    below = [z for z in zones if z.valid and z.bottom <= price]
    if not below:
        return None
    return max(below, key=lambda z: (z.top, z.base.day))
