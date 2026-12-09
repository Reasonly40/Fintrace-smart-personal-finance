import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.modules.classification.errors import (
    CategoryInactiveError,
    CategoryNotFoundError,
)
from app.modules.financial_core import service as ledger_service
from app.modules.financial_core.enums import TransactionType
from app.modules.financial_core.errors import (
    CategoryNotAllowedError,
    CategoryRequiredError,
    CategoryTypeMismatchError,
    ReversalNotEditableError,
    TransactionNotFoundError,
    TransactionReversedError,
)
from app.modules.operations.models import AuditLog
from tests.category_helpers import default_category_id, make_category
from tests.flow_helpers import post_new, reverse_existing
from tests.ledger_helpers import make_transaction, make_user, make_wallet

INCOME = TransactionType.INCOME
EXPENSE = TransactionType.EXPENSE
TRANSFER = TransactionType.TRANSFER
OPENING = TransactionType.OPENING_BALANCE


def world(db, email="a@example.com"):
    user = make_user(db, email)
    return user, make_wallet(db, user, "Dompet")


def create(
    db,
    user,
    kind,
    *,
    wallet=None,
    source=None,
    target=None,
    category_id=None,
    description=None,
    amount=10_000,
):
    return ledger_service.create_draft(
        db,
        user_id=user.id,
        transaction_type=kind,
        amount=amount,
        wallet_id=wallet.id if wallet else None,
        from_wallet_id=source.id if source else None,
        to_wallet_id=target.id if target else None,
        category_id=category_id,
        description=description,
        occurred_at=datetime.now(UTC),
    )


def update(db, user, tx, **changes):
    return ledger_service.update_transaction_details(
        db, user_id=user.id, transaction_id=tx.id, changes=changes
    )


def update_audit_rows(db):
    return (
        db.execute(
            select(AuditLog).where(AuditLog.action == "transaction.updated")
        )
        .scalars()
        .all()
    )


# ---------- pembuatan draft ----------


def test_expense_draft_stores_its_category(db_session):
    user, wallet = world(db_session)
    category = make_category(db_session, user, "Kopi", "EXPENSE")

    tx = create(db_session, user, EXPENSE, wallet=wallet, category_id=category.id)

    assert tx.category_id == category.id


def test_income_category_is_optional(db_session):
    user, wallet = world(db_session)

    tx = create(db_session, user, INCOME, wallet=wallet)

    assert tx.category_id is None


def test_income_can_use_a_global_category(db_session):
    user, wallet = world(db_session)
    category_id = default_category_id(db_session, "INCOME")

    tx = create(db_session, user, INCOME, wallet=wallet, category_id=category_id)

    assert tx.category_id == category_id


def test_expense_requires_a_category(db_session):
    user, wallet = world(db_session)

    with pytest.raises(CategoryRequiredError):
        create(db_session, user, EXPENSE, wallet=wallet)


@pytest.mark.parametrize("kind", [TRANSFER, OPENING])
def test_transfer_and_opening_balance_reject_a_category(db_session, kind):
    user, wallet = world(db_session)
    second = make_wallet(db_session, user, "Kedua")
    category_id = default_category_id(db_session, "EXPENSE")
    shape = (
        {"source": wallet, "target": second}
        if kind == TRANSFER
        else {"wallet": wallet}
    )

    with pytest.raises(CategoryNotAllowedError):
        create(db_session, user, kind, category_id=category_id, **shape)


@pytest.mark.parametrize("which", ["unknown", "foreign"])
def test_unknown_and_foreign_categories_look_the_same(db_session, which):
    user, wallet = world(db_session)
    stranger = make_user(db_session, "asing@example.com")
    foreign = make_category(db_session, stranger, "Milik Asing", "EXPENSE")
    category_id = uuid.uuid4() if which == "unknown" else foreign.id

    with pytest.raises(CategoryNotFoundError):
        create(
            db_session, user, EXPENSE, wallet=wallet, category_id=category_id
        )


def test_category_type_must_match_the_transaction_type(db_session):
    user, wallet = world(db_session)
    income_category = make_category(db_session, user, "Gaji Uji", "INCOME")

    with pytest.raises(CategoryTypeMismatchError):
        create(
            db_session,
            user,
            EXPENSE,
            wallet=wallet,
            category_id=income_category.id,
        )


def test_archived_category_cannot_be_chosen(db_session):
    user, wallet = world(db_session)
    archived = make_category(db_session, user, "Lama", "EXPENSE", is_active=False)

    with pytest.raises(CategoryInactiveError):
        create(db_session, user, EXPENSE, wallet=wallet, category_id=archived.id)


# ---------- posting ----------


def test_legacy_expense_draft_without_category_cannot_be_posted(db_session):
    user, wallet = world(db_session)
    legacy = make_transaction(
        db_session, user.id, transaction_type="EXPENSE", wallet_id=wallet.id
    )

    with pytest.raises(CategoryRequiredError):
        ledger_service.post_transaction(
            db_session, user_id=user.id, transaction_id=legacy.id
        )


def test_posting_is_allowed_after_the_category_was_archived(db_session):
    user, wallet = world(db_session)
    post_new(db_session, user, INCOME, 50_000, wallet=wallet)
    category = make_category(db_session, user, "Kopi", "EXPENSE")
    tx = create(db_session, user, EXPENSE, wallet=wallet, category_id=category.id)
    db_session.commit()
    category.is_active = False
    db_session.commit()

    posted = ledger_service.post_transaction(
        db_session, user_id=user.id, transaction_id=tx.id
    )

    assert posted.status == "POSTED"
    assert posted.category_id == category.id


# ---------- perubahan terkontrol ----------


@pytest.mark.parametrize("posted", [False, True])
def test_category_can_be_changed_on_draft_and_posted(db_session, posted):
    user, wallet = world(db_session)
    first = make_category(db_session, user, "Satu", "INCOME")
    second = make_category(db_session, user, "Dua", "INCOME")
    tx = create(db_session, user, INCOME, wallet=wallet, category_id=first.id)
    if posted:
        db_session.commit()
        ledger_service.post_transaction(
            db_session, user_id=user.id, transaction_id=tx.id
        )
        db_session.commit()

    updated = update(db_session, user, tx, category_id=second.id)

    assert updated.category_id == second.id


def test_description_can_be_changed_and_cleared(db_session):
    user, wallet = world(db_session)
    tx = create(db_session, user, INCOME, wallet=wallet, description="Awal")

    assert update(db_session, user, tx, description="Baru").description == "Baru"
    assert update(db_session, user, tx, description=None).description is None


def test_income_can_lose_its_category(db_session):
    user, wallet = world(db_session)
    category = make_category(db_session, user, "Gaji Uji", "INCOME")
    tx = create(db_session, user, INCOME, wallet=wallet, category_id=category.id)

    assert update(db_session, user, tx, category_id=None).category_id is None


def test_expense_cannot_lose_its_category(db_session):
    user, wallet = world(db_session)
    category_id = default_category_id(db_session, "EXPENSE")
    tx = create(db_session, user, EXPENSE, wallet=wallet, category_id=category_id)

    with pytest.raises(CategoryRequiredError):
        update(db_session, user, tx, category_id=None)


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("mismatch", CategoryTypeMismatchError),
        ("archived", CategoryInactiveError),
    ],
)
def test_update_validates_the_new_category(db_session, case, error):
    user, wallet = world(db_session)
    tx = create(db_session, user, INCOME, wallet=wallet)
    category = make_category(
        db_session,
        user,
        "Uji",
        "EXPENSE" if case == "mismatch" else "INCOME",
        is_active=case != "archived",
    )

    with pytest.raises(error):
        update(db_session, user, tx, category_id=category.id)


def test_resending_an_archived_category_is_a_no_op(db_session):
    user, wallet = world(db_session)
    category = make_category(db_session, user, "Lama", "INCOME")
    tx = create(db_session, user, INCOME, wallet=wallet, category_id=category.id)
    category.is_active = False
    db_session.flush()

    result = update(db_session, user, tx, category_id=category.id)

    assert result.category_id == category.id
    assert update_audit_rows(db_session) == []


def test_reversed_transaction_cannot_be_edited(db_session):
    user, wallet = world(db_session)
    income = post_new(db_session, user, INCOME, 50_000, wallet=wallet)
    reverse_existing(db_session, user, income)

    with pytest.raises(TransactionReversedError):
        update(db_session, user, income, description="x")


def test_reversal_cannot_be_edited(db_session):
    user, wallet = world(db_session)
    income = post_new(db_session, user, INCOME, 50_000, wallet=wallet)
    reversal = reverse_existing(db_session, user, income)

    with pytest.raises(ReversalNotEditableError):
        update(db_session, user, reversal, description="alasan baru")


@pytest.mark.parametrize("which", ["unknown", "foreign"])
def test_update_of_an_unknown_or_foreign_transaction_is_not_found(
    db_session, which
):
    owner, wallet = world(db_session, "pemilik@example.com")
    stranger = make_user(db_session, "asing@example.com")
    tx = create(db_session, owner, INCOME, wallet=wallet)
    target_id = uuid.uuid4() if which == "unknown" else tx.id

    with pytest.raises(TransactionNotFoundError):
        ledger_service.update_transaction_details(
            db_session,
            user_id=stranger.id,
            transaction_id=target_id,
            changes={"description": "x"},
        )


def test_unchanged_values_write_no_audit(db_session):
    user, wallet = world(db_session)
    tx = create(db_session, user, INCOME, wallet=wallet, description="Awal")

    update(db_session, user, tx, description="Awal")

    assert update_audit_rows(db_session) == []


def test_update_is_audited_with_field_names_and_category_ids(db_session):
    user, wallet = world(db_session)
    first = make_category(db_session, user, "Satu", "INCOME")
    second = make_category(db_session, user, "Dua", "INCOME")
    tx = create(db_session, user, INCOME, wallet=wallet, category_id=first.id)

    update(db_session, user, tx, category_id=second.id, description="Baru")

    [row] = update_audit_rows(db_session)
    assert row.resource_id == tx.id
    assert row.event_metadata == {
        "fields": ["category_id", "description"],
        "from_category_id": str(first.id),
        "to_category_id": str(second.id),
    }


def test_transfer_cannot_receive_a_category_on_update(db_session):
    user, wallet = world(db_session)
    second = make_wallet(db_session, user, "Kedua")
    tx = create(db_session, user, TRANSFER, source=wallet, target=second)

    with pytest.raises(CategoryNotAllowedError):
        update(
            db_session,
            user,
            tx,
            category_id=default_category_id(db_session, "EXPENSE"),
        )