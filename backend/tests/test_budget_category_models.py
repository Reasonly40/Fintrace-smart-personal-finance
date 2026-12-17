from datetime import date

import pytest

from tests.budget_helpers import (
    add_budget_category,
    build_budget_category,
    make_budget,
)
from tests.category_helpers import default_category_id, make_category
from tests.ledger_helpers import expect_rejected, make_user


def kopi(db, user):
    return make_category(db, user, "Kopi", "EXPENSE")


@pytest.mark.parametrize("limit", [0, -1])
def test_limit_must_be_positive(db_session, limit):
    user = make_user(db_session)
    budget = make_budget(db_session, user)

    expect_rejected(
        db_session, build_budget_category(budget, kopi(db_session, user), limit)
    )


def test_limit_cannot_exceed_the_rupiah_maximum(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)

    expect_rejected(
        db_session,
        build_budget_category(
            budget, kopi(db_session, user), 1_000_000_000_000_000
        ),
    )


def test_a_category_has_one_limit_per_budget(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    category = kopi(db_session, user)
    add_budget_category(db_session, budget, category)

    expect_rejected(
        db_session, build_budget_category(budget, category, 2_000_000)
    )


def test_limit_cannot_point_to_another_users_budget(db_session):
    owner = make_user(db_session, "pemilik@example.com")
    intruder = make_user(db_session, "penyusup@example.com")
    budget = make_budget(db_session, owner)
    category = kopi(db_session, intruder)

    expect_rejected(
        db_session,
        build_budget_category(budget, category, user_id=intruder.id),
    )


def test_foreign_category_is_rejected(db_session):
    me = make_user(db_session, "saya@example.com")
    other = make_user(db_session, "lain@example.com")
    budget = make_budget(db_session, me)
    theirs = make_category(db_session, other, "Milik Lain", "EXPENSE")

    expect_rejected(db_session, build_budget_category(budget, theirs))


def test_income_category_cannot_be_budgeted(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    income = make_category(db_session, user, "Gaji Uji", "INCOME")

    expect_rejected(db_session, build_budget_category(budget, income))


def test_archived_category_cannot_be_newly_budgeted(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    archived = make_category(
        db_session, user, "Lama", "EXPENSE", is_active=False
    )

    expect_rejected(db_session, build_budget_category(budget, archived))


def test_global_expense_category_can_be_budgeted(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    category_id = default_category_id(db_session, "EXPENSE")

    item = build_budget_category(budget, make_category_stub(category_id))
    db_session.add(item)
    db_session.flush()

    assert item.category_id == category_id


def make_category_stub(category_id):
    class Stub:
        id = category_id

    return Stub()


def test_archived_budget_rejects_new_categories(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user, status="ARCHIVED")

    expect_rejected(
        db_session, build_budget_category(budget, kopi(db_session, user))
    )


# ---------- tumpang tindih ----------


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 11, 15), date(2026, 12, 15)),  # tumpang tindih sebagian
        (date(2026, 11, 10), date(2026, 11, 20)),  # di dalam budget pertama
        (date(2026, 11, 1), date(2026, 11, 30)),  # periode sama persis
        (date(2026, 10, 15), date(2026, 11, 1)),  # bersentuhan di satu hari
    ],
)
def test_overlapping_periods_are_rejected_for_the_same_category(
    db_session, start, end
):
    user = make_user(db_session)
    category = kopi(db_session, user)
    add_budget_category(db_session, make_budget(db_session, user), category)
    second = make_budget(
        db_session, user, name="Tumpang", period_type="CUSTOM", start=start, end=end
    )

    expect_rejected(db_session, build_budget_category(second, category))


def test_adjacent_periods_are_allowed(db_session):
    user = make_user(db_session)
    category = kopi(db_session, user)
    add_budget_category(db_session, make_budget(db_session, user), category)
    december = make_budget(
        db_session,
        user,
        name="Desember",
        start=date(2026, 12, 1),
        end=date(2026, 12, 31),
    )

    add_budget_category(db_session, december, category)


def test_same_period_with_another_category_is_allowed(db_session):
    user = make_user(db_session)
    first = make_budget(db_session, user)
    second = make_budget(db_session, user, name="Sama")
    add_budget_category(db_session, first, kopi(db_session, user))

    add_budget_category(
        db_session, second, make_category(db_session, user, "Teh", "EXPENSE")
    )


def test_archived_budget_does_not_block_a_new_one(db_session):
    user = make_user(db_session)
    category = kopi(db_session, user)
    old = make_budget(db_session, user)
    add_budget_category(db_session, old, category)
    old.status = "ARCHIVED"
    db_session.flush()
    replacement = make_budget(db_session, user, name="Pengganti")

    add_budget_category(db_session, replacement, category)


def test_different_users_may_budget_the_same_global_category(db_session):
    category_id = default_category_id(db_session, "EXPENSE")
    stub = make_category_stub(category_id)
    for email in ("satu@example.com", "dua@example.com"):
        user = make_user(db_session, email)
        budget = make_budget(db_session, user)
        item = build_budget_category(budget, stub)
        db_session.add(item)
        db_session.flush()