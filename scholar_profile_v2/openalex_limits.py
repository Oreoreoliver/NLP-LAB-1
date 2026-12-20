"""Translate OpenAlex authentication and quota failures into resumable pauses."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import time


class OpenAlexPause(RuntimeError):
    """A run-level stop, distinct from an unavailable paper or a missing profile."""

    def __init__(self, reason: str, seconds: float | None = None):
        self.reason = reason
        self.retry_at = (datetime.fromtimestamp(math.ceil(time.time() + seconds), timezone.utc).isoformat()
                         if seconds is not None else None)
        super().__init__(f"OpenAlex: {reason}" + (f", retry after {self.retry_at}" if self.retry_at else ""))


def _seconds(value):
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return None
    return max(0, delay) if math.isfinite(delay) and delay <= 86400 * 365 else None


def check_openalex(status, headers, payload, *, last_attempt=False):
    """Pause immediately on daily limits. Short per-second throttles can retry."""
    if status == 401:
        raise OpenAlexPause("authentication_failed", 60)
    if status != 429:
        return
    headers = {k.lower(): v for k, v in headers.items()}
    reason = payload.get("reason") if isinstance(payload, dict) else None
    delay = _seconds(headers.get("retry-after"))
    reset = _seconds(headers.get("x-ratelimit-reset"))
    if reason == "daily_budget" or (not reason and headers.get("x-ratelimit-remaining") == "0"
                                     and reset is not None and delay == reset):
        # If the proxy stripped all timing headers, allow a later manual check.
        backoff = delay if delay is not None else reset
        raise OpenAlexPause("daily_budget", backoff if backoff is not None else 300)
    if last_attempt or (delay is not None and delay > 60):
        raise OpenAlexPause("rate_limited", delay if delay is not None else 60)
    return delay
