import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.modules.budget import service as budgets
from app.modules.budget.enums import BudgetPeriodType, ProgressStatus
from app.modules.budget.errors import (
    BudgetAlreadyArchivedError,
    BudgetArchivedError,
    BudgetNotFoundError,
    BudgetOverlapError,
    CategoryNotBudgetableError,
    InvalidBudgetPeriodError,
)
from app.modules.budget.models import Budget
from app.modules.classification.errors import (
    CategoryInactiveError,
    CategoryNotFoundError,
)
from app.modules.financial_core import service as ledger_service
from app.modules.financial_core.enums import TransactionType
from app.modules.operations.models import AuditLog
from tests.category_helpers import default_category_id, make_category
from tests.flow_helpers import post_new, reverse_existing
from tests.ledger_helpers import make_transaction, make_user, make_wallet

MONTHLY = BudgetPeriodType.MONTHLY
WEEKLY = BudgetPeriodType.WEEKLY
CUSTOM = BudgetPeriodType.CUSTOM
INCOME = TransactionType.INCOME
EXPENSE = TransactionType.EXPENSE
NOV = date(2026, 11, 10)
INSIDE = datetime(2026, 11, 15, 4, tzinfo=UTC)


def world(db, email="a@example.com"):
    user = make_user(db, email)
    return user, make_wallet(db, user)


def cat(db, user, name="Kopi"):
    return make_category(db, user, name, "EXPENSE")


def create(
    db, user, lines, *, name="November", period_type=MONTHLY, start=NOV, end=None
):
    return budgets.create_budget(
        db,
        user_id=user.id,
        name=name,
        period_type=period_type,
        start_date=start,
        end_date=end,
        categories=lines,
    )


def update(db, user, budget, **changes):
    return budgets.update_budget(
        db, user_id=user.id, budget_id=budget.id, changes=changes
    )


def archive(db, user, budget):
    return budgets.archive_budget(db, user_id=user.id, budget_id=budget.id)


def lines_of(db, budget):
    rows = budgets.get_budget_lines(
        db, user_id=budget.user_id, budget_id=budget.id
    )
    return {category.id: int(line.amount_limit) for line, category in rows}


def audit_rows(db, action):
    return (
        db.execute(select(AuditLog).where(AuditLog.action == action))
        .scalars()
        .all()
    )


def spend(db, user, wallet, category_id, amount, when, status="POSTED"):
    return make_transaction(
        db,
        user.id,
        transaction_type="EXPENSE",
        wallet_id=wallet.id,
        category_id=category_id,
        amount=Decimal(amount),
        status=status,
        occurred_at=when,
    )


def progress(db, user, budget, tz="Asia/Makassar"):
    return budgets.get_progress(
        db, user_id=user.id, budget_id=budget.id, timezone=tz
    )


def budget_count(db, user):
    return db.execute(
        select(func.count()).select_from(Budget).where(Budget.user_id == user.id)
    ).scalar_one()


# ---------- pembuatan ----------


def test_monthly_budget_resolves_its_period_and_stores_the_limits(db_session):
    user, _ = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")

    budget = create(db_session, user, [(kopi.id, 300_000), (teh.id, 100_000)])

    assert budget.start_date == date(2026, 11, 1)
    assert budget.end_date == date(2026, 11, 30)
    assert budget.period_type == "MONTHLY"
    assert budget.status == "ACTIVE"
    assert lines_of(db_session, budget) == {kopi.id: 300_000, teh.id: 100_000}


def test_weekly_budget_runs_monday_to_sunday(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)

    budget = create(
        db_session,
        user,
        [(kopi.id, 100_000)],
        period_type=WEEKLY,
        start=date(2026, 11, 25),
    )

    assert (budget.start_date, budget.end_date) == (
        date(2026, 11, 23),
        date(2026, 11, 29),
    )


def test_custom_budget_keeps_the_given_dates(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)

    budget = create(
        db_session,
        user,
        [(kopi.id, 100_000)],
        period_type=CUSTOM,
        start=date(2026, 11, 3),
        end=date(2026, 11, 20),
    )

    assert (budget.start_date, budget.end_date) == (
        date(2026, 11, 3),
        date(2026, 11, 20),
    )


def test_invalid_custom_period_is_rejected(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)

    with pytest.raises(InvalidBudgetPeriodError):
        create(db_session, user, [(kopi.id, 1_000)], period_type=CUSTOM)


@pytest.mark.parametrize("which", ["unknown", "foreign"])
def test_unknown_and_foreign_categories_are_not_found(db_session, which):
    user, _ = world(db_session)
    stranger = make_user(db_session, "asing@example.com")
    foreign = make_category(db_session, stranger, "Milik Asing", "EXPENSE")
    category_id = uuid.uuid4() if which == "unknown" else foreign.id

    with pytest.raises(CategoryNotFoundError):
        create(db_session, user, [(category_id, 1_000)])


def test_income_category_cannot_be_budgeted(db_session):
    user, _ = world(db_session)
    income = make_category(db_session, user, "Gaji Uji", "INCOME")

    with pytest.raises(CategoryNotBudgetableError):
        create(db_session, user, [(income.id, 1_000)])


def test_archived_category_cannot_be_budgeted(db_session):
    user, _ = world(db_session)
    archived = make_category(db_session, user, "Lama", "EXPENSE", is_active=False)

    with pytest.raises(CategoryInactiveError):
        create(db_session, user, [(archived.id, 1_000)])


def test_global_expense_category_can_be_budgeted(db_session):
    user, _ = world(db_session)
    category_id = default_category_id(db_session, "EXPENSE")

    budget = create(db_session, user, [(category_id, 1_000)])

    assert lines_of(db_session, budget) == {category_id: 1_000}


def test_overlap_is_rejected_atomically(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)
    create(db_session, user, [(kopi.id, 1_000)], name="Pertama")

    with pytest.raises(BudgetOverlapError) as caught:
        create(
            db_session,
            user,
            [(kopi.id, 2_000)],
            name="Kedua",
            period_type=CUSTOM,
            start=date(2026, 11, 20),
            end=date(2026, 12, 5),
        )

    assert "Pertama" in caught.value.message
    assert budget_count(db_session, user) == 1
    assert len(audit_rows(db_session, "budget.created")) == 1


def test_adjacent_periods_are_allowed(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)
    create(db_session, user, [(kopi.id, 1_000)], name="November")

    december = create(
        db_session,
        user,
        [(kopi.id, 1_000)],
        name="Desember",
        start=date(2026, 12, 5),
    )

    assert december.start_date == date(2026, 12, 1)


def test_other_users_do_not_conflict(db_session):
    category_id = default_category_id(db_session, "EXPENSE")
    for email in ("satu@example.com", "dua@example.com"):
        user, _ = world(db_session, email)
        create(db_session, user, [(category_id, 1_000)])


def test_archived_budget_frees_its_categories(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)
    old = create(db_session, user, [(kopi.id, 1_000)], name="Lama")
    archive(db_session, user, old)

    replacement = create(db_session, user, [(kopi.id, 2_000)], name="Baru")

    assert replacement.status == "ACTIVE"


def test_creation_is_audited_without_limits(db_session):
    user, _ = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")

    budget = create(db_session, user, [(kopi.id, 300_000), (teh.id, 100_000)])

    [row] = audit_rows(db_session, "budget.created")
    assert row.resource_id == budget.id
    assert row.event_metadata == {"period_type": "MONTHLY", "category_count": 2}


# ---------- perubahan ----------


def test_rename_is_audited(db_session):
    user, _ = world(db_session)
    budget = create(db_session, user, [(cat(db_session, user).id, 1_000)])

    updated = update(db_session, user, budget, name="Desember Hemat")

    assert updated.name == "Desember Hemat"
    [row] = audit_rows(db_session, "budget.updated")
    assert row.event_metadata == {"fields": ["name"]}


def test_categories_can_be_replaced(db_session):
    user, _ = world(db_session)
    kopi, teh, bensin = (
        cat(db_session, user, "Kopi"),
        cat(db_session, user, "Teh"),
        cat(db_session, user, "Bensin"),
    )
    budget = create(db_session, user, [(kopi.id, 300_000), (teh.id, 100_000)])

    update(
        db_session,
        user,
        budget,
        categories=[
            {"category_id": kopi.id, "amount_limit": 350_000},
            {"category_id": bensin.id, "amount_limit": 50_000},
        ],
    )

    assert lines_of(db_session, budget) == {kopi.id: 350_000, bensin.id: 50_000}
    [row] = audit_rows(db_session, "budget.updated")
    assert row.event_metadata == {"fields": ["categories"]}


def test_unchanged_update_is_a_no_op(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)
    budget = create(db_session, user, [(kopi.id, 300_000)])

    update(
        db_session,
        user,
        budget,
        name="November",
        categories=[{"category_id": kopi.id, "amount_limit": 300_000}],
    )

    assert audit_rows(db_session, "budget.updated") == []
    assert lines_of(db_session, budget) == {kopi.id: 300_000}


def test_update_cannot_add_an_overlapping_category(db_session):
    user, _ = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")
    create(db_session, user, [(kopi.id, 1_000)], name="A")
    other = create(db_session, user, [(teh.id, 1_000)], name="B")

    with pytest.raises(BudgetOverlapError):
        update(
            db_session,
            user,
            other,
            categories=[
                {"category_id": teh.id, "amount_limit": 1_000},
                {"category_id": kopi.id, "amount_limit": 1_000},
            ],
        )

    assert lines_of(db_session, other) == {teh.id: 1_000}


def test_archived_budget_cannot_be_updated(db_session):
    user, _ = world(db_session)
    budget = create(db_session, user, [(cat(db_session, user).id, 1_000)])
    archive(db_session, user, budget)

    with pytest.raises(BudgetArchivedError):
        update(db_session, user, budget, name="Baru")


@pytest.mark.parametrize("which", ["unknown", "foreign"])
def test_update_of_an_unknown_or_foreign_budget_is_not_found(db_session, which):
    owner, _ = world(db_session, "pemilik@example.com")
    stranger = make_user(db_session, "asing@example.com")
    budget = create(db_session, owner, [(cat(db_session, owner).id, 1_000)])
    budget_id = uuid.uuid4() if which == "unknown" else budget.id

    with pytest.raises(BudgetNotFoundError):
        budgets.update_budget(
            db_session,
            user_id=stranger.id,
            budget_id=budget_id,
            changes={"name": "x"},
        )


def test_archived_category_already_in_the_budget_can_stay_and_change(db_session):
    user, _ = world(db_session)
    kopi = cat(db_session, user)
    budget = create(db_session, user, [(kopi.id, 300_000)])
    kopi.is_active = False
    db_session.commit()

    update(
        db_session,
        user,
        budget,
        categories=[{"category_id": kopi.id, "amount_limit": 400_000}],
    )

    assert lines_of(db_session, budget) == {kopi.id: 400_000}


# ---------- arsip ----------


def test_archive_marks_the_budget_and_is_audited(db_session):
    user, _ = world(db_session)
    budget = create(db_session, user, [(cat(db_session, user).id, 1_000)])

    archived = archive(db_session, user, budget)

    assert archived.status == "ARCHIVED"
    [row] = audit_rows(db_session, "budget.archived")
    assert row.resource_id == budget.id


def test_archiving_twice_is_a_conflict(db_session):
    user, _ = world(db_session)
    budget = create(db_session, user, [(cat(db_session, user).id, 1_000)])
    archive(db_session, user, budget)

    with pytest.raises(BudgetAlreadyArchivedError):
        archive(db_session, user, budget)


def test_archiving_a_foreign_budget_is_not_found(db_session):
    owner, _ = world(db_session, "pemilik@example.com")
    stranger = make_user(db_session, "asing@example.com")
    budget = create(db_session, owner, [(cat(db_session, owner).id, 1_000)])

    with pytest.raises(BudgetNotFoundError):
        budgets.archive_budget(
            db_session, user_id=stranger.id, budget_id=budget.id
        )


# ---------- daftar ----------


def seed_three(db, user):
    nov = create(db, user, [(cat(db, user, "Kopi").id, 100_000)], name="Nov")
    dec = create(
        db,
        user,
        [(cat(db, user, "Teh").id, 50_000)],
        name="Des",
        start=date(2026, 12, 10),
    )
    old = create(
        db,
        user,
        [(cat(db, user, "Bensin").id, 70_000)],
        name="Okt",
        start=date(2026, 10, 10),
    )
    archive(db, user, old)
    return nov, dec, old


def names(summaries):
    return [summary.budget.name for summary in summaries]


def test_list_filters_by_status_and_date(db_session):
    user, _ = world(db_session)
    seed_three(db_session, user)

    def listed(**params):
        items, _total = budgets.list_budgets(db_session, user_id=user.id, **params)
        return names(items)

    assert listed() == ["Des", "Nov"]
    assert listed(status="archived") == ["Okt"]
    assert listed(status="all") == ["Des", "Nov", "Okt"]
    assert listed(active_on=date(2026, 11, 15)) == ["Nov"]
    assert listed(status="all", active_on=date(2026, 10, 20)) == ["Okt"]


def test_list_filters_by_period_type(db_session):
    user, _ = world(db_session)
    seed_three(db_session, user)
    create(
        db_session,
        user,
        [(cat(db_session, user, "Bakso").id, 1_000)],
        name="Kustom",
        period_type=CUSTOM,
        start=date(2027, 1, 1),
        end=date(2027, 1, 10),
    )

    items, total = budgets.list_budgets(
        db_session, user_id=user.id, period_type=CUSTOM
    )

    assert names(items) == ["Kustom"]
    assert total == 1


def test_list_reports_totals(db_session):
    user, _ = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")
    create(db_session, user, [(kopi.id, 300_000), (teh.id, 100_000)])

    [summary], _total = budgets.list_budgets(db_session, user_id=user.id)

    assert summary.total_limit == 400_000
    assert summary.category_count == 2


def test_list_paginates(db_session):
    user, _ = world(db_session)
    seed_three(db_session, user)

    first, total = budgets.list_budgets(
        db_session, user_id=user.id, status="all", limit=2, page=1
    )
    second, _ = budgets.list_budgets(
        db_session, user_id=user.id, status="all", limit=2, page=2
    )

    assert total == 3
    assert names(first) == ["Des", "Nov"]
    assert names(second) == ["Okt"]


# ---------- realisasi ----------


def test_progress_counts_only_posted_expenses_in_the_period_and_category(
    db_session,
):
    user, wallet = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")
    budget = create(db_session, user, [(kopi.id, 300_000)])
    spend(db_session, user, wallet, kopi.id, 100_000, INSIDE)  # dihitung
    spend(db_session, user, wallet, kopi.id, 40_000, INSIDE + timedelta(days=1))
    spend(db_session, user, wallet, kopi.id, 50_000, INSIDE, status="DRAFT")
    spend(db_session, user, wallet, kopi.id, 7_000, datetime(2026, 10, 15, tzinfo=UTC))
    spend(db_session, user, wallet, kopi.id, 9_000, datetime(2026, 12, 15, tzinfo=UTC))
    spend(db_session, user, wallet, teh.id, 5_000, INSIDE)  # kategori lain
    spend(db_session, user, wallet, kopi.id, 3_000, INSIDE, status="REVERSED")

    result = progress(db_session, user, budget)

    [item] = result.items
    assert item.spent == 140_000
    assert item.draft_amount == 50_000
    assert item.limit == 300_000
    assert item.remaining == 160_000
    assert result.total_spent == 140_000


@pytest.mark.parametrize(
    ("tz", "expected"), [("Asia/Makassar", 6_000), ("UTC", 12_000)]
)
def test_period_boundaries_follow_the_timezone(db_session, tz, expected):
    user, wallet = world(db_session)
    kopi = cat(db_session, user)
    budget = create(db_session, user, [(kopi.id, 1_000_000)])
    moments = [
        (1_000, datetime(2026, 10, 31, 15, 59, 59, tzinfo=UTC)),
        (2_000, datetime(2026, 10, 31, 16, 0, 0, tzinfo=UTC)),
        (4_000, datetime(2026, 11, 30, 15, 59, 59, tzinfo=UTC)),
        (8_000, datetime(2026, 11, 30, 16, 0, 0, tzinfo=UTC)),
    ]
    for amount, when in moments:
        spend(db_session, user, wallet, kopi.id, amount, when)

    result = progress(db_session, user, budget, tz)

    assert result.items[0].spent == expected


def test_statuses_and_totals(db_session):
    user, wallet = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")
    budget = create(db_session, user, [(kopi.id, 100_000), (teh.id, 200_000)])
    spend(db_session, user, wallet, kopi.id, 80_000, INSIDE)
    spend(db_session, user, wallet, teh.id, 250_000, INSIDE)

    result = progress(db_session, user, budget)

    rows = [
        (i.category.name, i.status, i.percent_used, i.remaining)
        for i in result.items
    ]
    assert rows == [
        ("Kopi", ProgressStatus.WARNING, 80, 20_000),
        ("Teh", ProgressStatus.EXCEEDED, 125, -50_000),
    ]
    assert result.total_limit == 300_000
    assert result.total_spent == 330_000
    assert result.total_remaining == -30_000
    assert result.total_percent == 110
    assert result.total_status is ProgressStatus.EXCEEDED


def current_period():
    today = datetime.now(UTC).date()
    return today - timedelta(days=2), today + timedelta(days=2)


def test_posting_over_the_limit_is_allowed(db_session):
    user, wallet = world(db_session)
    post_new(db_session, user, INCOME, 100_000, wallet=wallet)
    category_id = default_category_id(db_session, "EXPENSE")
    start, end = current_period()
    budget = create(
        db_session,
        user,
        [(category_id, 10_000)],
        period_type=CUSTOM,
        start=start,
        end=end,
    )

    post_new(db_session, user, EXPENSE, 20_000, wallet=wallet)

    [item] = progress(db_session, user, budget).items
    assert item.spent == 20_000
    assert item.status is ProgressStatus.EXCEEDED
    assert item.remaining == -10_000


def test_reversal_neutralises_the_spending(db_session):
    user, wallet = world(db_session)
    post_new(db_session, user, INCOME, 100_000, wallet=wallet)
    category_id = default_category_id(db_session, "EXPENSE")
    start, end = current_period()
    budget = create(
        db_session,
        user,
        [(category_id, 50_000)],
        period_type=CUSTOM,
        start=start,
        end=end,
    )
    expense = post_new(db_session, user, EXPENSE, 30_000, wallet=wallet)
    assert progress(db_session, user, budget).items[0].spent == 30_000

    reverse_existing(db_session, user, expense)

    assert progress(db_session, user, budget).items[0].spent == 0


def test_recategorising_moves_the_spending(db_session):
    user, wallet = world(db_session)
    kopi, teh = cat(db_session, user, "Kopi"), cat(db_session, user, "Teh")
    budget = create(db_session, user, [(kopi.id, 100_000), (teh.id, 100_000)])
    tx = spend(db_session, user, wallet, kopi.id, 60_000, INSIDE)

    def spent_by_name():
        return {
            i.category.name: i.spent for i in progress(db_session, user, budget).items
        }

    assert spent_by_name() == {"Kopi": 60_000, "Teh": 0}

    ledger_service.update_transaction_details(
        db_session,
        user_id=user.id,
        transaction_id=tx.id,
        changes={"category_id": teh.id},
    )

    assert spent_by_name() == {"Kopi": 0, "Teh": 60_000}


def test_archived_budget_progress_is_readable(db_session):
    user, wallet = world(db_session)
    kopi = cat(db_session, user)
    budget = create(db_session, user, [(kopi.id, 100_000)])
    spend(db_session, user, wallet, kopi.id, 10_000, INSIDE)
    archive(db_session, user, budget)

    result = progress(db_session, user, budget)

    assert result.items[0].spent == 10_000


def test_progress_of_a_foreign_budget_is_not_found(db_session):
    owner, _ = world(db_session, "pemilik@example.com")
    stranger = make_user(db_session, "asing@example.com")
    budget = create(db_session, owner, [(cat(db_session, owner).id, 1_000)])

    with pytest.raises(BudgetNotFoundError):
        budgets.get_progress(
            db_session,
            user_id=stranger.id,
            budget_id=budget.id,
            timezone="UTC",
        )


def test_other_users_spending_is_not_counted(db_session):
    user, _ = world(db_session)
    stranger = make_user(db_session, "asing@example.com")
    stranger_wallet = make_wallet(db_session, stranger)
    category_id = default_category_id(db_session, "EXPENSE")
    budget = create(db_session, user, [(category_id, 100_000)])
    spend(db_session, stranger, stranger_wallet, category_id, 70_000, INSIDE)

    result = progress(db_session, user, budget)

    assert result.items[0].spent == 0


def test_archived_category_keeps_its_spending_visible(db_session):
    user, wallet = world(db_session)
    kopi = cat(db_session, user)
    budget = create(db_session, user, [(kopi.id, 100_000)])
    spend(db_session, user, wallet, kopi.id, 10_000, INSIDE)
    kopi.is_active = False
    db_session.flush()

    [item] = progress(db_session, user, budget).items

    assert item.category.is_active is False
    assert item.spent == 10_000