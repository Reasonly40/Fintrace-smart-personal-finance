import uuid
from datetime import date

import pytest

from app.modules.budget.models import Budget
from tests.budget_helpers import build_budget, make_budget
from tests.ledger_helpers import (
    expect_flush_rejected,
    expect_rejected,
    make_user,
)


def test_budget_gets_uuid_and_defaults(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    db_session.refresh(budget)

    assert isinstance(budget.id, uuid.UUID)
    assert budget.currency == "IDR"
    assert budget.status == "ACTIVE"
    assert budget.created_at.tzinfo is not None


@pytest.mark.parametrize("name", ["", "   ", " Bulanan", "Bulanan "])
def test_budget_name_must_be_trimmed_and_not_blank(db_session, name):
    user = make_user(db_session)

    expect_rejected(db_session, build_budget(user, name=name))


def test_period_type_must_be_known(db_session):
    user = make_user(db_session)

    expect_rejected(db_session, build_budget(user, period_type="DAILY"))


def test_status_must_be_known(db_session):
    user = make_user(db_session)

    expect_rejected(db_session, build_budget(user, status="PAUSED"))


def test_end_date_cannot_precede_start_date(db_session):
    user = make_user(db_session)

    expect_rejected(
        db_session,
        build_budget(
            user,
            period_type="CUSTOM",
            start=date(2026, 11, 20),
            end=date(2026, 11, 19),
        ),
    )


def test_a_full_leap_year_is_the_longest_allowed_span(db_session):
    user = make_user(db_session)

    make_budget(
        db_session,
        user,
        period_type="YEARLY",
        start=date(2028, 1, 1),
        end=date(2028, 12, 31),
    )


def test_span_longer_than_a_year_is_rejected(db_session):
    user = make_user(db_session)

    expect_rejected(
        db_session,
        build_budget(
            user,
            period_type="CUSTOM",
            start=date(2028, 1, 1),
            end=date(2029, 1, 1),
        ),
    )


def test_budget_requires_an_existing_user(db_session):
    expect_rejected(
        db_session,
        Budget(
            user_id=uuid.uuid4(),
            name="Hantu",
            period_type="MONTHLY",
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
        ),
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("start_date", date(2026, 10, 1)),
        ("end_date", date(2026, 12, 31)),
        ("period_type", "CUSTOM"),
    ],
)
def test_budget_period_is_locked_after_creation(db_session, field, value):
    user = make_user(db_session)
    budget = make_budget(db_session, user)

    setattr(budget, field, value)

    expect_flush_rejected(db_session)


def test_budget_can_be_renamed_and_archived(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)

    budget.name = "November Hemat"
    db_session.flush()
    budget.status = "ARCHIVED"
    db_session.flush()

    assert budget.status == "ARCHIVED"


def test_archived_budget_is_final(db_session):
    user = make_user(db_session)
    budget = make_budget(db_session, user)
    budget.status = "ARCHIVED"
    db_session.flush()

    budget.status = "ACTIVE"

    expect_flush_rejected(db_session)