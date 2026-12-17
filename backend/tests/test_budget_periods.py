from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.timezones import date_range_to_utc
from app.modules.budget.enums import BudgetPeriodType
from app.modules.budget.errors import InvalidBudgetPeriodError
from app.modules.budget.periods import resolve_period

WEEKLY = BudgetPeriodType.WEEKLY
MONTHLY = BudgetPeriodType.MONTHLY
YEARLY = BudgetPeriodType.YEARLY
CUSTOM = BudgetPeriodType.CUSTOM


@pytest.mark.parametrize(
    ("anchor", "expected"),
    [
        (date(2026, 11, 23), (date(2026, 11, 23), date(2026, 11, 29))),  # Senin
        (date(2026, 11, 29), (date(2026, 11, 23), date(2026, 11, 29))),  # Minggu
        (date(2026, 12, 2), (date(2026, 11, 30), date(2026, 12, 6))),  # Rabu
    ],
)
def test_weekly_period_runs_monday_to_sunday(anchor, expected):
    assert resolve_period(WEEKLY, anchor) == expected


@pytest.mark.parametrize(
    ("anchor", "expected"),
    [
        (date(2026, 11, 15), (date(2026, 11, 1), date(2026, 11, 30))),
        (date(2026, 2, 10), (date(2026, 2, 1), date(2026, 2, 28))),
        (date(2028, 2, 10), (date(2028, 2, 1), date(2028, 2, 29))),
        (date(2026, 12, 31), (date(2026, 12, 1), date(2026, 12, 31))),
    ],
)
def test_monthly_period_follows_the_calendar(anchor, expected):
    assert resolve_period(MONTHLY, anchor) == expected


def test_yearly_period_is_the_calendar_year():
    assert resolve_period(YEARLY, date(2026, 7, 4)) == (
        date(2026, 1, 1),
        date(2026, 12, 31),
    )


def test_custom_period_is_taken_as_given():
    assert resolve_period(CUSTOM, date(2026, 11, 3), date(2026, 11, 20)) == (
        date(2026, 11, 3),
        date(2026, 11, 20),
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 11, 3), None),
        (date(2026, 11, 20), date(2026, 11, 3)),
        (date(2026, 1, 1), date(2027, 1, 2)),  # 366 hari
    ],
)
def test_invalid_custom_periods_are_rejected(start, end):
    with pytest.raises(InvalidBudgetPeriodError):
        resolve_period(CUSTOM, start, end)


@pytest.mark.parametrize("kind", [WEEKLY, MONTHLY, YEARLY])
def test_end_date_is_only_for_custom_periods(kind):
    with pytest.raises(InvalidBudgetPeriodError):
        resolve_period(kind, date(2026, 11, 3), date(2026, 11, 20))


def test_month_in_makassar_time_starts_eight_hours_before_utc():
    begin, finish = date_range_to_utc(
        date(2026, 11, 1), date(2026, 11, 30), "Asia/Makassar"
    )

    assert begin == datetime(2026, 10, 31, 16, tzinfo=UTC)
    assert finish == datetime(2026, 11, 30, 16, tzinfo=UTC)


def test_utc_range_is_midnight_to_midnight():
    begin, finish = date_range_to_utc(
        date(2026, 11, 1), date(2026, 11, 1), "UTC"
    )

    assert begin == datetime(2026, 11, 1, tzinfo=UTC)
    assert finish == datetime(2026, 11, 2, tzinfo=UTC)


def test_daylight_saving_day_is_twenty_three_hours_long():
    begin, finish = date_range_to_utc(
        date(2026, 3, 8), date(2026, 3, 8), "America/New_York"
    )

    assert begin == datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert finish == datetime(2026, 3, 9, 4, tzinfo=UTC)
    assert finish - begin == timedelta(hours=23)