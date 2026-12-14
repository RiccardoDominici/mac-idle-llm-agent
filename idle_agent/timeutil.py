"""Time helpers shared by the proactive tasks: every comparison is between timezone-aware instants.

Three shapes of time meet there: the agent's clock (naive local datetime), the times we store
(`2026-12-09T22:30:00+00:00`) and the ones Notion gives for the pages it created
(`2026-12-09T22:30:00.000Z`, which datetime.fromisoformat refuses before Python 3.11).
"""
from __future__ import annotations

import datetime as dt


def aware(now: dt.datetime) -> dt.datetime:
    """Naive datetimes are local time (the agent's clock)."""
    return now if now.tzinfo else now.astimezone()


def instant(value) -> dt.datetime | None:
    """A datetime or an ISO string → aware datetime; None if it cannot be read.
    Strings without an offset are UTC (that is how the queue stores them)."""
    if isinstance(value, dt.datetime):
        return aware(value)
    text = str(value or "").strip()
    if text[-1:] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
