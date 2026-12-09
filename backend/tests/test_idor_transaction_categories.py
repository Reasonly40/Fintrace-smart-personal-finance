import uuid

import pytest

from tests.api_helpers import (
    TRANSACTIONS,
    draft_body,
    global_category,
    new_category,
    new_draft,
    new_wallet,
)
from tests.helpers import csrf_headers, sign_up_and_login


@pytest.fixture
def alice(client):
    sign_up_and_login(client, "alice@example.com")
    return client


@pytest.fixture
def bob(second_client):
    sign_up_and_login(second_client, "bob@example.com")
    return second_client


def create_with_category(c, wallet_id, category_id):
    return c.post(
        TRANSACTIONS,
        json=draft_body(wallet_id, "EXPENSE", 1_000, category_id=category_id),
        headers=csrf_headers(c),
    )


def test_user_cannot_use_a_foreign_category(alice, bob):
    theirs = new_category(bob, "Rahasia Bob", "EXPENSE")
    wallet = new_wallet(alice)

    response = create_with_category(alice, wallet["id"], theirs["id"])

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "category_not_found"
    assert alice.get(TRANSACTIONS).json()["total"] == 0


def test_foreign_and_nonexistent_categories_look_identical(alice, bob):
    theirs = new_category(bob, "Rahasia Bob", "EXPENSE")
    wallet = new_wallet(alice)

    foreign = create_with_category(alice, wallet["id"], theirs["id"])
    missing = create_with_category(alice, wallet["id"], str(uuid.uuid4()))

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_both_users_can_use_the_global_categories(alice, bob):
    for user in (alice, bob):
        wallet = new_wallet(user)
        category = global_category(user, "Lainnya", "EXPENSE")

        response = create_with_category(user, wallet["id"], category["id"])

        assert response.status_code == 201


def test_user_cannot_recategorise_a_foreign_transaction(alice, bob):
    victim = new_draft(bob, new_wallet(bob)["id"], "EXPENSE", 1_000)
    mine = new_category(alice, "Milik Alice", "EXPENSE")

    response = alice.patch(
        f"{TRANSACTIONS}/{victim['id']}",
        json={"category_id": mine["id"]},
        headers=csrf_headers(alice),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "transaction_not_found"
    # Korban tidak terpengaruh sama sekali
    assert bob.get(f"{TRANSACTIONS}/{victim['id']}").json() == victim


def test_foreign_and_nonexistent_transactions_look_identical_on_patch(
    alice, bob
):
    victim = new_draft(bob, new_wallet(bob)["id"], "EXPENSE", 1_000)

    foreign = alice.patch(
        f"{TRANSACTIONS}/{victim['id']}",
        json={"description": "x"},
        headers=csrf_headers(alice),
    )
    missing = alice.patch(
        f"{TRANSACTIONS}/{uuid.uuid4()}",
        json={"description": "x"},
        headers=csrf_headers(alice),
    )

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_category_filter_only_returns_own_transactions(alice, bob):
    mine = new_draft(alice, new_wallet(alice)["id"], "EXPENSE", 1_000)
    theirs = new_draft(bob, new_wallet(bob)["id"], "EXPENSE", 2_000)
    shared_category = mine["category_id"]
    assert shared_category == theirs["category_id"]

    alice_items = alice.get(
        TRANSACTIONS, params={"category_id": shared_category}
    ).json()["items"]
    bob_items = bob.get(
        TRANSACTIONS, params={"category_id": shared_category}
    ).json()["items"]

    assert [item["id"] for item in alice_items] == [mine["id"]]
    assert [item["id"] for item in bob_items] == [theirs["id"]]