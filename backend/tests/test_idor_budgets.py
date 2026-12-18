import uuid

import pytest

from tests.api_helpers import (
    BUDGETS,
    global_category,
    limit_line,
    new_budget,
    new_category,
)
from tests.helpers import csrf_headers, sign_up_and_login

ATTACKS = ["GET", "PROGRESS", "PATCH", "ARCHIVE"]


@pytest.fixture
def alice(client):
    sign_up_and_login(client, "alice@example.com")
    return client


@pytest.fixture
def bob(second_client):
    sign_up_and_login(second_client, "bob@example.com")
    return second_client


def victim_budget(bob):
    category = global_category(bob, "Lainnya", "EXPENSE")
    return new_budget(bob, [limit_line(category, 100_000)], name="Rahasia Bob")


def call(c, kind, budget_id):
    url = f"{BUDGETS}/{budget_id}"
    if kind == "GET":
        return c.get(url)
    if kind == "PROGRESS":
        return c.get(f"{url}/progress")
    if kind == "PATCH":
        return c.patch(url, json={"name": "Dibajak"}, headers=csrf_headers(c))
    return c.post(f"{url}/archive", headers=csrf_headers(c))


def test_each_user_lists_only_own_budgets(alice, bob):
    new_budget(
        alice,
        [limit_line(global_category(alice, "Lainnya", "EXPENSE"), 1_000)],
        name="Milik Alice",
    )
    victim_budget(bob)

    assert [b["name"] for b in alice.get(BUDGETS).json()["items"]] == ["Milik Alice"]
    assert [b["name"] for b in bob.get(BUDGETS).json()["items"]] == ["Rahasia Bob"]


@pytest.mark.parametrize("kind", ATTACKS)
def test_user_cannot_touch_a_foreign_budget(alice, bob, kind):
    victim = victim_budget(bob)

    response = call(alice, kind, victim["id"])

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "budget_not_found"
    # Korban tidak terpengaruh sama sekali
    assert bob.get(f"{BUDGETS}/{victim['id']}").json() == victim


@pytest.mark.parametrize("kind", ATTACKS)
def test_foreign_and_nonexistent_ids_look_identical(alice, bob, kind):
    victim = victim_budget(bob)

    foreign = call(alice, kind, victim["id"])
    missing = call(alice, kind, uuid.uuid4())

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_user_cannot_budget_a_foreign_category(alice, bob):
    theirs = new_category(bob, "Rahasia Bob", "EXPENSE")

    response = alice.post(
        BUDGETS,
        json={
            "name": "Salah Alamat",
            "period_type": "MONTHLY",
            "start_date": "2026-11-10",
            "categories": [limit_line(theirs, 1_000)],
        },
        headers=csrf_headers(alice),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "category_not_found"
    assert alice.get(BUDGETS).json()["total"] == 0


def test_user_id_in_body_cannot_target_another_user(alice, bob):
    bob_id = bob.get("/api/v1/auth/me").json()["id"]
    category = global_category(alice, "Lainnya", "EXPENSE")

    response = alice.post(
        BUDGETS,
        json={
            "name": "Salah Alamat",
            "period_type": "MONTHLY",
            "start_date": "2026-11-10",
            "categories": [limit_line(category, 1_000)],
            "user_id": bob_id,
        },
        headers=csrf_headers(alice),
    )

    assert response.status_code == 422
    assert bob.get(BUDGETS).json()["total"] == 0


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", BUDGETS, None),
        ("POST", BUDGETS, {"name": "X"}),
        ("GET", f"{BUDGETS}/{uuid.uuid4()}", None),
        ("PATCH", f"{BUDGETS}/{uuid.uuid4()}", {"name": "X"}),
        ("POST", f"{BUDGETS}/{uuid.uuid4()}/archive", None),
        ("GET", f"{BUDGETS}/{uuid.uuid4()}/progress", None),
    ],
)
def test_budget_endpoints_require_login(client, method, path, payload):
    kwargs = {"json": payload} if payload is not None else {}

    response = client.request(method, path, **kwargs)

    assert response.status_code == 401