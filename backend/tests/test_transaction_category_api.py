import uuid

import pytest
from sqlalchemy import select

from app.modules.operations.models import AuditLog
from tests.api_helpers import (
    TRANSACTIONS,
    balance_of,
    draft_body,
    fund,
    global_category,
    new_category,
    new_draft,
    new_key,
    new_wallet,
    post_ok,
    reverse_ok,
    spend,
    transfer_body,
)
from tests.helpers import csrf_headers, sign_up_and_login


@pytest.fixture
def me(client):
    sign_up_and_login(client, "budi@example.com")
    return client


def create_raw(c, body, headers=None):
    return c.post(
        TRANSACTIONS, json=body, headers=headers or csrf_headers(c)
    )


def patch_tx(c, transaction_id, payload):
    return c.patch(
        f"{TRANSACTIONS}/{transaction_id}",
        json=payload,
        headers=csrf_headers(c),
    )


# ---------- pembuatan ----------


def test_expense_draft_with_a_category(me):
    wallet = new_wallet(me)
    kopi = new_category(me, "Kopi", "EXPENSE", icon="coffee")

    response = create_raw(
        me, draft_body(wallet["id"], "EXPENSE", 25_000, category_id=kopi["id"])
    )

    assert response.status_code == 201
    body = response.json()
    assert body["category_id"] == kopi["id"]
    assert body["category"]["name"] == "Kopi"
    assert body["category"]["icon"] == "coffee"


def test_expense_without_a_category_is_rejected(me):
    wallet = new_wallet(me)

    response = create_raw(me, draft_body(wallet["id"], "EXPENSE", 25_000))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "category_required"
    assert me.get(TRANSACTIONS).json()["total"] == 0


def test_income_category_is_optional(me):
    wallet = new_wallet(me)

    response = create_raw(me, draft_body(wallet["id"], "INCOME", 25_000))

    assert response.status_code == 201
    assert response.json()["category_id"] is None
    assert response.json()["category"] is None


@pytest.mark.parametrize("kind", ["TRANSFER", "OPENING_BALANCE"])
def test_transfer_and_opening_balance_reject_a_category(me, kind):
    first = new_wallet(me, "A")
    second = new_wallet(me, "B")
    category = global_category(me, "Lainnya", "EXPENSE")
    if kind == "TRANSFER":
        body = transfer_body(first["id"], second["id"], category_id=category["id"])
    else:
        body = draft_body(
            first["id"], "OPENING_BALANCE", 1_000, category_id=category["id"]
        )

    response = create_raw(me, body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "category_not_allowed"


def test_category_type_must_match(me):
    wallet = new_wallet(me)
    expense_category = global_category(me, "Lainnya", "EXPENSE")

    response = create_raw(
        me,
        draft_body(wallet["id"], "INCOME", 1_000, category_id=expense_category["id"]),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "category_type_mismatch"


def test_archived_category_cannot_be_chosen(me):
    wallet = new_wallet(me)
    kopi = new_category(me, "Kopi", "EXPENSE")
    me.post(f"/api/v1/categories/{kopi['id']}/archive", headers=csrf_headers(me))

    response = create_raw(
        me, draft_body(wallet["id"], "EXPENSE", 1_000, category_id=kopi["id"])
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "category_inactive"


def test_unknown_category_is_not_found(me):
    wallet = new_wallet(me)

    response = create_raw(
        me,
        draft_body(
            wallet["id"], "EXPENSE", 1_000, category_id=str(uuid.uuid4())
        ),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "category_not_found"


def test_malformed_category_id_is_a_validation_error(me):
    wallet = new_wallet(me)

    response = create_raw(
        me, draft_body(wallet["id"], "EXPENSE", 1_000, category_id="bukan-uuid")
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_same_key_with_a_different_category_is_a_conflict(me):
    wallet = new_wallet(me)
    first = new_category(me, "Satu", "EXPENSE")
    second = new_category(me, "Dua", "EXPENSE")
    headers = {**csrf_headers(me), "Idempotency-Key": new_key()}
    create_raw(
        me,
        draft_body(wallet["id"], "EXPENSE", 1_000, category_id=first["id"]),
        headers,
    )

    response = create_raw(
        me,
        draft_body(wallet["id"], "EXPENSE", 1_000, category_id=second["id"]),
        headers,
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_key_reused"


# ---------- perubahan terkontrol ----------


def test_posted_expense_can_be_recategorised_without_touching_the_ledger(me):
    wallet = new_wallet(me)
    fund(me, wallet["id"], 100_000)
    expense = spend(me, wallet["id"], 30_000)
    kopi = new_category(me, "Kopi", "EXPENSE")

    response = patch_tx(me, expense["id"], {"category_id": kopi["id"]})

    assert response.status_code == 200
    body = response.json()
    assert body["category_id"] == kopi["id"]
    assert body["category"]["name"] == "Kopi"
    assert body["status"] == "POSTED"
    assert body["entries"] == expense["entries"]
    assert balance_of(me, wallet["id"]) == 70_000


def test_posted_transaction_description_can_be_changed(me):
    wallet = new_wallet(me)
    income = fund(me, wallet["id"], 100_000)

    response = patch_tx(me, income["id"], {"description": "  Gaji November "})

    assert response.status_code == 200
    assert response.json()["description"] == "Gaji November"


def test_patch_requires_at_least_one_field(me):
    wallet = new_wallet(me)
    draft = new_draft(me, wallet["id"])

    assert patch_tx(me, draft["id"], {}).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"amount": 1},
        {"wallet_id": "11111111-1111-1111-1111-111111111111"},
        {"status": "DRAFT"},
    ],
)
def test_patch_rejects_locked_fields(me, payload):
    wallet = new_wallet(me)
    income = fund(me, wallet["id"], 100_000)

    assert patch_tx(me, income["id"], payload).status_code == 422
    assert me.get(f"{TRANSACTIONS}/{income['id']}").json() == income


def test_patch_requires_csrf_token(me):
    wallet = new_wallet(me)
    draft = new_draft(me, wallet["id"])

    response = me.patch(
        f"{TRANSACTIONS}/{draft['id']}", json={"description": "x"}
    )

    assert response.status_code == 403
    assert me.get(f"{TRANSACTIONS}/{draft['id']}").json() == draft


def test_patch_requires_login(client):
    response = client.patch(
        f"{TRANSACTIONS}/{uuid.uuid4()}", json={"description": "x"}
    )

    assert response.status_code == 401


def test_reversed_transaction_cannot_be_patched(me):
    wallet = new_wallet(me)
    income = fund(me, wallet["id"], 100_000)
    reverse_ok(me, income["id"])

    response = patch_tx(me, income["id"], {"description": "x"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "transaction_reversed"


def test_reversal_cannot_be_patched(me):
    wallet = new_wallet(me)
    income = fund(me, wallet["id"], 100_000)
    reversal = reverse_ok(me, income["id"])["reversal"]

    response = patch_tx(me, reversal["id"], {"description": "alasan baru"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "reversal_not_editable"


def test_expense_cannot_lose_its_category(me):
    wallet = new_wallet(me)
    draft = new_draft(me, wallet["id"], "EXPENSE", 1_000)

    response = patch_tx(me, draft["id"], {"category_id": None})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "category_required"


def test_patch_unknown_transaction(me):
    response = patch_tx(me, uuid.uuid4(), {"description": "x"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "transaction_not_found"


def test_patch_with_malformed_id(me):
    assert patch_tx(me, "bukan-uuid", {"description": "x"}).status_code == 422


# ---------- daftar ----------


def test_list_filters_by_category(me):
    wallet = new_wallet(me)
    kopi = new_category(me, "Kopi", "EXPENSE")
    with_kopi = new_draft(
        me, wallet["id"], "EXPENSE", 1_000, category_id=kopi["id"]
    )
    new_draft(me, wallet["id"], "EXPENSE", 2_000)
    new_draft(me, wallet["id"], "INCOME", 3_000)

    items = me.get(TRANSACTIONS, params={"category_id": kopi["id"]}).json()

    assert [item["id"] for item in items["items"]] == [with_kopi["id"]]
    assert items["items"][0]["category_id"] == kopi["id"]


def test_list_rejects_a_malformed_category_id(me):
    response = me.get(TRANSACTIONS, params={"category_id": "bukan-uuid"})

    assert response.status_code == 422


# ---------- audit dan reversal ----------


def test_recategorising_is_audited_with_category_ids(me, db_session):
    wallet = new_wallet(me)
    fund(me, wallet["id"], 100_000)
    expense = spend(me, wallet["id"], 30_000)
    kopi = new_category(me, "Kopi", "EXPENSE")
    patch_tx(me, expense["id"], {"category_id": kopi["id"]})

    [row] = (
        db_session.execute(
            select(AuditLog).where(AuditLog.action == "transaction.updated")
        )
        .scalars()
        .all()
    )

    assert row.resource_id == uuid.UUID(expense["id"])
    assert row.event_metadata["fields"] == ["category_id"]
    assert row.event_metadata["from_category_id"] == expense["category_id"]
    assert row.event_metadata["to_category_id"] == kopi["id"]


def test_reversal_carries_no_category_but_the_original_keeps_its(me):
    wallet = new_wallet(me)
    fund(me, wallet["id"], 100_000)
    kopi = new_category(me, "Kopi", "EXPENSE")
    draft = new_draft(
        me, wallet["id"], "EXPENSE", 30_000, category_id=kopi["id"]
    )
    post_ok(me, draft["id"])

    result = reverse_ok(me, draft["id"])

    assert result["reversal"]["category_id"] is None
    assert result["original"]["category_id"] == kopi["id"]