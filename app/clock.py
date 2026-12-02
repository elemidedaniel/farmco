"""Time helpers.

Every timestamp is stored as naive UTC. Anything a person reads, or any day/month
grouping, is converted to the shop's local time zone (default Africa/Lagos).
Code calls `clock.utcnow()` so tests can freeze time.
"""
from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("FARMCO_TIMEZONE", "Africa/Lagos"))


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(dt: datetime) -> datetime:
    """Naive UTC -> aware local time."""
    return dt.replace(tzinfo=timezone.utc).astimezone(TZ)


def local_to_utc(dt: datetime) -> datetime:
    """Local wall-clock time (naive or aware) -> naive UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def local_today() -> date:
    return to_local(utcnow()).date()


def day_bounds_utc(d: date) -> tuple[datetime, datetime]:
    """[start, end) of a local calendar day, as naive UTC."""
    start = datetime.combine(d, time.min, tzinfo=TZ)
    end = datetime.combine(d + timedelta(days=1), time.min, tzinfo=TZ)
    return (
        start.astimezone(timezone.utc).replace(tzinfo=None),
        end.astimezone(timezone.utc).replace(tzinfo=None),
    )


def range_bounds_utc(d1: date, d2: date) -> tuple[datetime, datetime]:
    """Inclusive local dates d1..d2 as a naive-UTC [start, end) range."""
    return day_bounds_utc(d1)[0], day_bounds_utc(d2)[1]
