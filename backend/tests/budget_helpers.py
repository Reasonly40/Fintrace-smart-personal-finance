from datetime import date
from decimal import Decimal

from app.modules.budget.models import Budget, BudgetCategory


def build_budget(
    user,
    name="November",
    start=date(2026, 11, 1),
    end=date(2026, 11, 30),
    period_type="MONTHLY",
    **extra,
):
    return Budget(
        user_id=user.id,
        name=name,
        period_type=period_type,
        start_date=start,
        end_date=end,
        **extra,
    )


def make_budget(db, user, **kwargs):
    budget = build_budget(user, **kwargs)
    db.add(budget)
    db.flush()
    return budget


def build_budget_category(budget, category, limit=1_000_000, user_id=None):
    return BudgetCategory(
        user_id=user_id or budget.user_id,
        budget_id=budget.id,
        category_id=category.id,
        amount_limit=Decimal(limit),
    )


def add_budget_category(db, budget, category, limit=1_000_000):
    item = build_budget_category(budget, category, limit)
    db.add(item)
    db.flush()
    return item