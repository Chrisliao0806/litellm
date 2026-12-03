"""The per-customer tokens-per-day limit (hooks/tars_daily_tokens.py)."""

import asyncio
from datetime import datetime, timezone

import pytest

from tars_daily_tokens import (
    DailyTokenLimiter,
    DailyTokenLimitExceeded,
    next_reset,
    positive_int,
    utc_day,
)

NOON = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
NEXT_DAY = datetime(2026, 12, 4, 0, 5, tzinfo=timezone.utc)


class Recorded:
    """LiteLLM's daily-usage table: tokens by (customer, day), counting how often it is read."""

    def __init__(self, tokens=None):
        self.tokens = dict(tokens or {})
        self.reads = 0
        self.readable = True

    async def __call__(self, customer, day):
        self.reads += 1
        return self.tokens.get((customer, day), 0) if self.readable else None


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def check(limiter, recorded, customer="u-1", limit=100, now=NOON):
    return asyncio.run(limiter.check(customer=customer, limit=limit, now=now, load=recorded))


class TestDays:
    def test_a_day_is_the_utc_date(self):
        taipei_morning = datetime.fromisoformat("2026-12-04T07:30:00+08:00")
        assert utc_day(taipei_morning) == "2026-12-03"

    def test_the_limit_resets_at_the_next_utc_midnight(self):
        assert next_reset(NOON) == datetime(2026, 12, 4, tzinfo=timezone.utc)

    @pytest.mark.parametrize("value", [0, -5, None, "100", 1.5, True])
    def test_only_a_positive_whole_number_is_a_limit(self, value):
        assert positive_int(value) is None


class TestLimit:
    def test_calls_pass_until_the_tokens_are_used(self):
        limiter, recorded = DailyTokenLimiter(), Recorded()
        check(limiter, recorded)
        limiter.record("u-1", 60, NOON)
        check(limiter, recorded)
        limiter.record("u-1", 60, NOON)
        with pytest.raises(DailyTokenLimitExceeded) as refused:
            check(limiter, recorded)
        assert (refused.value.limit, refused.value.used) == (100, 120)
        assert "tokens per day" in str(refused.value)
        assert "2026-12-04 00:00:00 UTC" in str(refused.value)

    def test_usage_recorded_before_a_restart_counts(self):
        recorded = Recorded({("u-1", "2026-12-03"): 100})
        with pytest.raises(DailyTokenLimitExceeded):
            check(DailyTokenLimiter(), recorded)

    def test_each_customer_has_its_own_count(self):
        limiter, recorded = DailyTokenLimiter(), Recorded()
        check(limiter, recorded, customer="u-1")
        check(limiter, recorded, customer="u-2")
        limiter.record("u-1", 500, NOON)
        check(limiter, recorded, customer="u-2")
        with pytest.raises(DailyTokenLimitExceeded):
            check(limiter, recorded, customer="u-1")

    def test_a_new_day_starts_from_nothing(self):
        limiter, recorded = DailyTokenLimiter(), Recorded()
        check(limiter, recorded)
        limiter.record("u-1", 500, NOON)
        check(limiter, recorded, now=NEXT_DAY)
        assert limiter.used("u-1", "2026-12-03") == 0

    def test_a_customer_that_was_never_checked_is_not_counted(self):
        limiter = DailyTokenLimiter()
        limiter.record("no-limit", 10_000, NOON)
        limiter.record(None, 10_000, NOON)
        assert limiter.used("no-limit", "2026-12-03") == 0


class TestRecordedUsage:
    def test_it_is_read_once_per_interval_not_per_call(self):
        clock = Clock()
        limiter, recorded = DailyTokenLimiter(refresh_seconds=60, clock=clock), Recorded()
        check(limiter, recorded)
        check(limiter, recorded)
        assert recorded.reads == 1
        clock.now = 61
        check(limiter, recorded)
        assert recorded.reads == 2

    def test_another_instances_usage_arrives_with_the_next_read(self):
        clock = Clock()
        limiter, recorded = DailyTokenLimiter(refresh_seconds=60, clock=clock), Recorded()
        check(limiter, recorded)
        recorded.tokens[("u-1", "2026-12-03")] = 150
        check(limiter, recorded)
        clock.now = 61
        with pytest.raises(DailyTokenLimitExceeded):
            check(limiter, recorded)

    def test_a_call_already_written_is_not_counted_twice(self):
        clock = Clock()
        limiter, recorded = DailyTokenLimiter(refresh_seconds=60, clock=clock), Recorded()
        check(limiter, recorded)
        limiter.record("u-1", 70, NOON)
        recorded.tokens[("u-1", "2026-12-03")] = 70
        clock.now = 61
        check(limiter, recorded)
        assert limiter.used("u-1", "2026-12-03") == 70

    def test_calls_not_yet_written_are_kept_over_a_stale_read(self):
        clock = Clock()
        limiter, recorded = DailyTokenLimiter(refresh_seconds=60, clock=clock), Recorded()
        check(limiter, recorded, limit=1000)
        limiter.record("u-1", 300, NOON)
        clock.now = 61
        check(limiter, recorded, limit=1000)
        assert limiter.used("u-1", "2026-12-03") == 300

    def test_usage_that_cannot_be_read_does_not_refuse_the_call(self):
        limiter, recorded = DailyTokenLimiter(), Recorded()
        recorded.readable = False
        check(limiter, recorded)
        limiter.record("u-1", 100, NOON)
        with pytest.raises(DailyTokenLimitExceeded):
            check(limiter, recorded)
