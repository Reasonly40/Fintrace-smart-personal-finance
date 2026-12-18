import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.modules.budget import service as budgets
from app.modules.budget.enums import BudgetPeriodType
from app.modules.budget.reconciliation import reconcile_budget
from app.modules.financial_core import service as ledger_service
from app.modules.financial_core.enums import TransactionType
from app.modules.financial_core.reconciliation import reconcile_user
from tests.category_helpers import make_category
from tests.flow_helpers import post_new, reverse_existing
from tests.ledger_helpers import (
    add_entry,
    asset_account,
    control_account,
    make_transaction,
    make_user,
    make_wallet,
    validate_deferred,
)

MONTHLY = BudgetPeriodType.MONTHLY
EXPENSE = TransactionType.EXPENSE
INCOME = TransactionType.INCOME
TRANSFER = TransactionType.TRANSFER
TZ = "Asia/Makassar"
INSIDE = datetime(2026, 11, 15, 4, tzinfo=UTC)
OUTSIDE = datetime(2026, 10, 15, tzinfo=UTC)


def setup(db, email="a@example.com", funds=50_000_000):
    user = make_user(db, email)
    wallet = make_wallet(db, user, "Dompet")
    post_new(db, user, INCOME, funds, wallet=wallet)
    kopi = make_category(db, user, "Kopi", "EXPENSE")
    teh = make_category(db, user, "Teh", "EXPENSE")
    bensin = make_category(db, user, "Bensin", "EXPENSE")
    return user, wallet, kopi, teh, bensin


def november_budget(db, user, *categories):
    return budgets.create_budget(
        db,
        user_id=user.id,
        name="November",
        period_type=MONTHLY,
        start_date=date(2026, 11, 10),
        end_date=None,
        categories=[(category.id, 1_000_000) for category in categories],
    )


def draft_expense(db, user, wallet, category, amount, when=INSIDE):
    tx = ledger_service.create_draft(
        db,
        user_id=user.id,
        transaction_type=EXPENSE,
        amount=amount,
        wallet_id=wallet.id,
        category_id=category.id,
        occurred_at=when,
    )
    db.commit()
    return tx


def post_expense(db, user, wallet, category, amount, when=INSIDE):
    tx = draft_expense(db, user, wallet, category, amount, when)
    ledger_service.post_transaction(
        db, user_id=user.id, transaction_id=tx.id
    )
    db.commit()
    return tx


def recategorize(db, user, tx, category):
    return ledger_service.update_transaction_details(
        db,
        user_id=user.id,
        transaction_id=tx.id,
        changes={"category_id": category.id},
    )


def reconcile(db, user, budget, tz=TZ):
    return reconcile_budget(
        db, user_id=user.id, budget_id=budget.id, timezone=tz
    )


def spent(db, user, budget, tz=TZ):
    progress = budgets.get_progress(
        db, user_id=user.id, budget_id=budget.id, timezone=tz
    )
    return {item.category.name: item.spent for item in progress.items}


# ---------- budget yang sehat ----------


def test_clean_budget_reconciles_with_the_ledger(db_session):
    user, wallet, kopi, teh, bensin = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    post_expense(db_session, user, wallet, kopi, 100_000)
    post_expense(db_session, user, wallet, kopi, 40_000, INSIDE + timedelta(days=1))
    post_expense(db_session, user, wallet, teh, 25_000)
    post_expense(db_session, user, wallet, bensin, 70_000)  # tidak dianggarkan
    post_expense(db_session, user, wallet, kopi, 9_000, OUTSIDE)  # di luar periode

    result = reconcile(db_session, user, budget)

    assert result.is_consistent
    assert result.reported_total == result.ledger_total == 165_000
    assert spent(db_session, user, budget) == {"Kopi": 140_000, "Teh": 25_000}


def test_reversal_reconciles(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    wrong = post_expense(db_session, user, wallet, kopi, 100_000)
    post_expense(db_session, user, wallet, kopi, 40_000)

    reverse_existing(db_session, user, wrong)

    assert spent(db_session, user, budget) == {"Kopi": 40_000, "Teh": 0}
    assert reconcile(db_session, user, budget).is_consistent


def test_recategorised_expense_reconciles(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    tx = post_expense(db_session, user, wallet, kopi, 60_000)

    recategorize(db_session, user, tx, teh)

    assert spent(db_session, user, budget) == {"Kopi": 0, "Teh": 60_000}
    assert reconcile(db_session, user, budget).is_consistent


def test_reversal_follows_the_category_the_original_has_now(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    tx = post_expense(db_session, user, wallet, kopi, 60_000)
    recategorize(db_session, user, tx, teh)

    reverse_existing(db_session, user, tx)

    assert spent(db_session, user, budget) == {"Kopi": 0, "Teh": 0}
    assert reconcile(db_session, user, budget).is_consistent


def test_drafts_are_excluded_on_both_sides(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    post_expense(db_session, user, wallet, kopi, 10_000)
    draft_expense(db_session, user, wallet, kopi, 50_000)

    result = reconcile(db_session, user, budget)

    assert spent(db_session, user, budget)["Kopi"] == 10_000
    assert result.is_consistent
    assert result.reported_total == result.ledger_total == 10_000


def test_other_users_spending_is_excluded_on_both_sides(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    other, other_wallet, other_kopi, _, _ = setup(db_session, "lain@example.com")
    post_expense(db_session, other, other_wallet, other_kopi, 80_000)
    post_expense(db_session, user, wallet, kopi, 5_000)

    result = reconcile(db_session, user, budget)

    assert result.is_consistent
    assert result.reported_total == result.ledger_total == 5_000


@pytest.mark.parametrize(
    ("tz", "expected"), [("Asia/Makassar", 6_000), ("UTC", 12_000)]
)
def test_both_views_agree_at_the_period_boundaries(db_session, tz, expected):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    moments = [
        (1_000, datetime(2026, 10, 31, 15, 59, 59, tzinfo=UTC)),
        (2_000, datetime(2026, 10, 31, 16, 0, 0, tzinfo=UTC)),
        (4_000, datetime(2026, 11, 30, 15, 59, 59, tzinfo=UTC)),
        (8_000, datetime(2026, 11, 30, 16, 0, 0, tzinfo=UTC)),
    ]
    for amount, when in moments:
        post_expense(db_session, user, wallet, kopi, amount, when)

    result = reconcile(db_session, user, budget, tz)

    assert result.is_consistent
    assert result.reported_total == result.ledger_total == expected


def test_income_and_transfers_never_count_as_spending(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    second = make_wallet(db_session, user, "Kedua")
    post_new(db_session, user, TRANSFER, 500_000, source=wallet, target=second)
    post_new(db_session, user, INCOME, 700_000, wallet=second)

    result = reconcile(db_session, user, budget)

    assert result.is_consistent
    assert result.reported_total == result.ledger_total == 0


def test_archived_budget_still_reconciles(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    post_expense(db_session, user, wallet, kopi, 30_000)
    budgets.archive_budget(db_session, user_id=user.id, budget_id=budget.id)

    result = reconcile(db_session, user, budget)

    assert result.is_consistent
    assert result.reported_total == 30_000


# ---------- pemeriksa harus bisa mendeteksi data rusak ----------


def test_checker_flags_a_journal_that_disagrees_with_the_header(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    tx = make_transaction(
        db_session,
        user.id,
        transaction_type="EXPENSE",
        wallet_id=wallet.id,
        category_id=kopi.id,
        amount=Decimal(100_000),
        status="POSTED",
        occurred_at=INSIDE,
    )
    expense_account = control_account(db_session, user.id, "EXPENSE_CONTROL")
    add_entry(db_session, tx, expense_account.id, "DEBIT", amount=Decimal(90_000))
    add_entry(
        db_session,
        tx,
        asset_account(db_session, wallet).id,
        "CREDIT",
        amount=Decimal(90_000),
    )

    result = reconcile(db_session, user, budget)

    assert not result.is_consistent
    [mismatch] = result.mismatches
    assert (mismatch.category_id, mismatch.reported, mismatch.ledger) == (
        kopi.id,
        100_000,
        90_000,
    )


def test_checker_flags_a_posted_expense_without_a_journal(db_session):
    user, wallet, kopi, teh, _ = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    make_transaction(
        db_session,
        user.id,
        transaction_type="EXPENSE",
        wallet_id=wallet.id,
        category_id=kopi.id,
        amount=Decimal(100_000),
        status="POSTED",
        occurred_at=INSIDE,
    )

    result = reconcile(db_session, user, budget)

    assert not result.is_consistent
    [mismatch] = result.mismatches
    assert (mismatch.reported, mismatch.ledger) == (100_000, 0)


# ---------- aktivitas acak melawan model independen ----------


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_activity_keeps_budget_and_ledger_in_agreement(db_session, seed):
    """Aktivitas acak (benih tetap). Setiap langkah dibandingkan dengan
    pembukuan sederhana di Python dan dengan jurnal ledger."""
    rng = random.Random(seed)
    user, wallet, kopi, teh, bensin = setup(db_session)
    budget = november_budget(db_session, user, kopi, teh)
    categories = [kopi, teh, bensin]
    dates = {
        INSIDE: True,
        INSIDE + timedelta(days=7): True,
        datetime(2026, 10, 20, tzinfo=UTC): False,
        datetime(2026, 12, 20, tzinfo=UTC): False,
    }
    live = []  # pengeluaran POSTED yang belum dibalik

    for _ in range(50):
        action = rng.choice(
            ["expense", "expense", "expense", "draft", "reverse", "recategorize"]
        )
        if action == "expense":
            category = rng.choice(categories)
            amount = rng.randrange(1, 20) * 1_000
            when = rng.choice(list(dates))
            tx = post_expense(db_session, user, wallet, category, amount, when)
            live.append(
                {
                    "tx": tx,
                    "category": category,
                    "amount": amount,
                    "in_period": dates[when],
                }
            )
        elif action == "draft":
            draft_expense(
                db_session,
                user,
                wallet,
                rng.choice(categories),
                3_000,
                rng.choice(list(dates)),
            )
        elif live and action == "reverse":
            entry = live.pop(rng.randrange(len(live)))
            reverse_existing(db_session, user, entry["tx"])
        elif live and action == "recategorize":
            entry = rng.choice(live)
            target = rng.choice(
                [c for c in categories if c.id != entry["category"].id]
            )
            recategorize(db_session, user, entry["tx"], target)
            entry["category"] = target

        expected = {"Kopi": 0, "Teh": 0}
        for entry in live:
            name = entry["category"].name
            if entry["in_period"] and name in expected:
                expected[name] += entry["amount"]
        assert spent(db_session, user, budget) == expected
        assert reconcile(db_session, user, budget).is_consistent

    assert reconcile_user(db_session, user_id=user.id).is_consistent
    validate_deferred(db_session)