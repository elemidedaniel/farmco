"""Weight estimates for batches (used to share costs fairly) and small helpers shared by the batch code."""
from __future__ import annotations

from datetime import date, timedelta

from .models import Batch

# Used only when nobody has weighed a sample yet: a rough average live weight in kg.
DEFAULT_KG = {"layer": 1.8, "fish": 0.5, "broiler": None, "other": 1.0}
BROILER_START_KG, BROILER_END_KG, BROILER_DAYS = 0.04, 2.5, 45


def avg_kg_series(batch: Batch, samples: list[tuple[date, int]]) -> list[tuple[date, int]]:
    """Average weight of one bird or fish as (day, milli-kg) points: real samples if any, else a simple growth guess."""
    if samples:
        return samples
    if batch.kind == "broiler":
        days = batch.expected_days or BROILER_DAYS
        return [(batch.started_on, round(BROILER_START_KG * 1000)), (batch.started_on + timedelta(days=days), round(BROILER_END_KG * 1000))]
    return [(batch.started_on, round((DEFAULT_KG.get(batch.kind) or 1.0) * 1000))]


def alive_by_day(batch: Batch, deaths: list[tuple[date, int]], start: date, end: date):
    """(day, birds alive) for every day from start to end."""
    deaths = sorted(deaths)
    i, gone, day = 0, 0, start
    while i < len(deaths) and deaths[i][0] <= start - timedelta(days=1):
        gone += deaths[i][1]
        i += 1
    while day <= end:
        while i < len(deaths) and deaths[i][0] <= day:
            gone += deaths[i][1]
            i += 1
        yield day, max(0, batch.start_count - gone)
        day += timedelta(days=1)


def weight_days(batch: Batch, deaths, samples, end: date):
    """(day, total live kg on the farm that day) from the batch's first day to `end`. Birds that have died stop counting."""
    from .herd import daily_weights

    series = avg_kg_series(batch, samples)
    avg = dict(daily_weights(series, batch.started_on, end))
    for day, alive in alive_by_day(batch, deaths, batch.started_on, end):
        yield day, alive * avg.get(day, series[-1][1]) / 1000
