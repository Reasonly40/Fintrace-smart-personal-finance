import calendar
from datetime import date, timedelta

from app.modules.budget.enums import BudgetPeriodType
from app.modules.budget.errors import InvalidBudgetPeriodError

MAX_SPAN_DAYS = 365


def resolve_period(
    period_type: BudgetPeriodType, start: date, end: date | None = None
) -> tuple[date, date]:
    """Awal dan akhir (inklusif) periode budget.

    Untuk WEEKLY, MONTHLY, dan YEARLY, `start` boleh tanggal mana pun di
    dalam periode dan `end` tidak boleh diisi. CUSTOM memerlukan keduanya.
    """
    if period_type == BudgetPeriodType.CUSTOM:
        if end is None:
            raise InvalidBudgetPeriodError(
                "end_date wajib diisi untuk periode CUSTOM."
            )
        if end < start:
            raise InvalidBudgetPeriodError(
                "end_date tidak boleh sebelum start_date."
            )
        if (end - start).days > MAX_SPAN_DAYS:
            raise InvalidBudgetPeriodError(
                "Periode budget maksimum satu tahun."
            )
        return start, end

    if end is not None:
        raise InvalidBudgetPeriodError(
            "end_date hanya dipakai untuk periode CUSTOM."
        )
    if period_type == BudgetPeriodType.WEEKLY:
        monday = start - timedelta(days=start.weekday())
        return monday, monday + timedelta(days=6)
    if period_type == BudgetPeriodType.MONTHLY:
        first = start.replace(day=1)
        last_day = calendar.monthrange(start.year, start.month)[1]
        return first, first.replace(day=last_day)
    return date(start.year, 1, 1), date(start.year, 12, 31)