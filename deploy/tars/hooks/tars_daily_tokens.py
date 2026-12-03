"""A per-customer tokens-per-day limit for ordinary calls.

LiteLLM stores ``tpd_limit`` on a budget and hands it to every request of a customer
on that budget, but only its batch limiter reads it: chat, responses, messages and
generateContent calls go through however many tokens the customer has used today.
This module is the missing check, kept free of LiteLLM so it runs under plain pytest;
``tars_hooks.DailyTokenLimitHook`` feeds it the customer, the limit and the usage.

A day is a UTC date, the one LiteLLM's own daily-usage table is keyed on: the usage
recorded there is what a restarted gateway, and every other gateway instance, starts
from.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Dict, Optional, Tuple

#: How long a customer's recorded usage is trusted before it is read again. LiteLLM
#: writes usage to its database in batches, so a shorter interval reads the same rows.
REFRESH_SECONDS = 60.0

#: Reads the tokens LiteLLM has recorded for a customer on a UTC day; None when it cannot say.
LoadRecorded = Callable[[str, str], Awaitable[Optional[int]]]


class DailyTokenLimitExceeded(Exception):
    """The customer has used its tokens for the day."""

    def __init__(self, *, customer: str, limit: int, used: int, resets_at: datetime):
        self.customer = customer
        self.limit = limit
        self.used = used
        self.resets_at = resets_at
        super().__init__(
            f"Rate limit exceeded for end_user: {customer}. Limit type: tokens per day. "
            f"Current limit: {limit}, Used: {used}. Limit resets at: {resets_at:%Y-%m-%d %H:%M:%S} UTC"
        )


def utc_day(now: datetime) -> str:
    """The UTC date ``now`` falls on, as LiteLLM's daily-usage table writes it."""
    return now.astimezone(timezone.utc).strftime("%Y-%m-%d")


def next_reset(now: datetime) -> datetime:
    """The next UTC midnight after ``now``."""
    today = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=1)


def positive_int(value: object) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


class DailyTokenLimiter:
    """Holds customers to their tokens-per-day limit.

    Usage is the larger of what LiteLLM has recorded and what this process has seen:
    recorded usage carries the other instances and the time before a restart, and this
    process's own count carries the calls LiteLLM has not written yet. Taking the larger
    never counts a call twice, at the price of missing other instances' newest calls.
    Only customers that were checked are counted, so one without a limit costs nothing.
    """

    def __init__(self, refresh_seconds: float = REFRESH_SECONDS, clock: Callable[[], float] = time.monotonic):
        self._refresh_seconds = refresh_seconds
        self._clock = clock
        self._used: Dict[Tuple[str, str], int] = {}
        self._read_at: Dict[Tuple[str, str], float] = {}

    def used(self, customer: str, day: str) -> int:
        return self._used.get((customer, day), 0)

    def record(self, customer: Optional[str], tokens: object, now: datetime) -> None:
        """Count a finished call's tokens for a customer already being held to a limit."""
        key = (customer or "", utc_day(now))
        spent = positive_int(tokens)
        if spent is None or key not in self._used:
            return
        self._used[key] += spent

    async def check(self, *, customer: str, limit: int, now: datetime, load: LoadRecorded) -> None:
        """Raise ``DailyTokenLimitExceeded`` once the customer's usage reaches ``limit``.

        Recorded usage that cannot be read leaves the count as it is: the limit then
        holds on what this process has seen, and is not a reason to refuse the call.
        """
        day = utc_day(now)
        key = (customer, day)
        if self._is_stale(key):
            recorded = await load(customer, day)
            self._forget_other_days(day)
            self._used[key] = max(self._used.get(key, 0), recorded or 0)
            self._read_at[key] = self._clock()
        used = self._used[key]
        if used >= limit:
            raise DailyTokenLimitExceeded(customer=customer, limit=limit, used=used, resets_at=next_reset(now))

    def _is_stale(self, key: Tuple[str, str]) -> bool:
        read_at = self._read_at.get(key)
        return read_at is None or self._clock() - read_at >= self._refresh_seconds

    def _forget_other_days(self, day: str) -> None:
        for key in [key for key in self._used if key[1] != day]:
            self._used.pop(key, None)
            self._read_at.pop(key, None)
