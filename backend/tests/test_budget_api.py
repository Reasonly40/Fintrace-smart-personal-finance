import uuid

import pytest

from tests.api_helpers import (
    BUDGETS,
    fund,
    global_category,
    limit_line,
    new_budget,
    new_category,
    new_draft,
    new_wallet,
    post_tx,
)
from tests.helpers import csrf_headers, sign_up_and_login

ME = "/api/v1/auth/me"
CATEGORIES = "/api/v1/categories"


@pytest.fixture
def me(client):
    sign_up_and_login(client, "budi@example.com")
    return client


def body(c, **override):
    category = global_category(c, "Lainnya", "EXPENSE")
    data = {
        "name": "November",
        "period_type": "MONTHLY",
        "start_date": "2026-11-10",
        "categories": [limit_line(category, 100_000)],
    }
    data.update(override)
    return data


def post(c, payload):
    return c.post(BUDGETS, json=payload, headers=csrf_headers(c))


def patch(c, budget_id, payload):
    return c.patch(
        f"{BUDGETS}/{budget_id}", json=payload, headers=csrf_headers(c)
    )


def progress(c, budget_id):
    return c.get(f"{BUDGETS}/{budget_id}/progress").json()


def item(data, name):
    return next(i for i in data["items"] if i["category"]["name"] == name)


# ---------- buat ----------


def test_create_budget_success(me):
    kopi = new_category(me, "Kopi", "EXPENSE")
    teh = new_category(me, "Teh", "EXPENSE")

    response = post(
        me,
        {
            "name": "  November ",
            "period_type": "MONTHLY",
            "start_date": "2026-11-10",
            "categories": [limit_line(kopi, 300_000), limit_line(teh, 100_000)],
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "November"
    assert (data["start_date"], data["end_date"]) == ("2026-11-01", "2026-11-30")
    assert data["status"] == "ACTIVE"
    assert data["currency"] == "IDR"
    assert data["total_limit"] == 400_000
    assert data["category_count"] == 2
    assert [(c["category"]["name"], c["amount_limit"]) for c in data["categories"]] == [
        ("Kopi", 300_000),
        ("Teh", 100_000),
    ]
    assert "user_id" not in data


def test_create_requires_login_and_csrf(me, second_client):
    payload = body(me)

    assert second_client.post(BUDGETS, json=payload).status_code == 401
    forged = me.post(BUDGETS, json=payload)
    assert forged.status_code == 403
    assert me.get(BUDGETS).json()["total"] == 0


@pytest.mark.parametrize(
    "override",
    [
        {"name": "   "},
        {"name": "x" * 81},
        {"categories": []},
        {"period_type": "DAILY"},
        {"start_date": "bukan-tanggal"},
        {"user_id": "11111111-1111-1111-1111-111111111111"},
    ],
)
def test_create_rejects_invalid_input(me, override):
    response = post(me, body(me, **override))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_create_requires_categories(me):
    payload = body(me)
    del payload["categories"]

    assert post(me, payload).status_code == 422


def test_create_rejects_duplicate_categories(me):
    category = global_category(me, "Lainnya", "EXPENSE")
    line = limit_line(category, 1_000)

    response = post(me, body(me, categories=[line, line]))

    assert response.status_code == 422


@pytest.mark.parametrize("limit", [0, 100.5])
def test_create_rejects_invalid_limits(me, limit):
    category = global_category(me, "Lainnya", "EXPENSE")

    response = post(me, body(me, categories=[limit_line(category, limit)]))

    assert response.status_code == 422


@pytest.mark.parametrize(
    "override",
    [
        {"end_date": "2026-11-30"},  # bulanan tidak memakai end_date
        {"period_type": "CUSTOM"},  # custom wajib end_date
        {"period_type": "CUSTOM", "end_date": "2026-11-01"},  # akhir sebelum awal
        {"period_type": "CUSTOM", "end_date": "2028-01-01"},  # lebih dari setahun
    ],
)
def test_create_rejects_invalid_periods(me, override):
    response = post(me, body(me, **override))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_budget_period"


@pytest.mark.parametrize("case", ["income", "archived", "unknown"])
def test_create_enforces_category_rules(me, case):
    if case == "income":
        category_id = new_category(me, "Gaji Uji", "INCOME")["id"]
        expected = (422, "category_not_budgetable")
    elif case == "archived":
        category_id = new_category(me, "Lama", "EXPENSE")["id"]
        me.post(f"{CATEGORIES}/{category_id}/archive", headers=csrf_headers(me))
        expected = (409, "category_inactive")
    else:
        category_id = str(uuid.uuid4())
        expected = (404, "category_not_found")
    line = {"category_id": category_id, "amount_limit": 1_000}

    response = post(me, body(me, categories=[line]))

    assert (response.status_code, response.json()["error"]["code"]) == expected


def test_overlapping_budget_is_a_conflict(me):
    category = global_category(me, "Lainnya", "EXPENSE")
    new_budget(me, [limit_line(category, 1_000)])

    response = post(me, body(me, name="Tumpang"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "budget_period_overlap"


# ---------- baca dan daftar ----------


def test_get_and_list_budgets(me):
    kopi = new_category(me, "Kopi", "EXPENSE")
    teh = new_category(me, "Teh", "EXPENSE")
    november = new_budget(me, [limit_line(kopi, 300_000)], name="November")
    december = new_budget(
        me, [limit_line(teh, 50_000)], name="Desember", start_date="2026-12-10"
    )

    assert me.get(f"{BUDGETS}/{november['id']}").json() == november
    listed = me.get(BUDGETS).json()
    assert [b["name"] for b in listed["items"]] == ["Desember", "November"]
    assert listed["items"][0]["total_limit"] == 50_000
    assert "categories" not in listed["items"][0]
    on_date = me.get(BUDGETS, params={"active_on": "2026-11-15"}).json()
    assert [b["id"] for b in on_date["items"]] == [november["id"]]
    assert me.get(BUDGETS, params={"status": "archived"}).json()["total"] == 0
    assert december["status"] == "ACTIVE"


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"limit": 101},
        {"status": "x"},
        {"period_type": "DAILY"},
        {"active_on": "bukan-tanggal"},
    ],
)
def test_list_rejects_invalid_params(me, params):
    assert me.get(BUDGETS, params=params).status_code == 422


def test_get_unknown_and_malformed_ids(me):
    unknown = me.get(f"{BUDGETS}/{uuid.uuid4()}")

    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "budget_not_found"
    assert me.get(f"{BUDGETS}/bukan-uuid").status_code == 422


# ---------- ubah dan arsip ----------


def test_patch_renames_and_replaces_categories(me):
    kopi = new_category(me, "Kopi", "EXPENSE")
    teh = new_category(me, "Teh", "EXPENSE")
    bensin = new_category(me, "Bensin", "EXPENSE")
    budget = new_budget(me, [limit_line(kopi, 300_000), limit_line(teh, 100_000)])

    response = patch(
        me,
        budget["id"],
        {
            "name": "November Hemat",
            "categories": [limit_line(kopi, 350_000), limit_line(bensin, 50_000)],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "November Hemat"
    assert data["total_limit"] == 400_000
    assert [(c["category"]["name"], c["amount_limit"]) for c in data["categories"]] == [
        ("Bensin", 50_000),
        ("Kopi", 350_000),
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"period_type": "WEEKLY"},
        {"start_date": "2026-12-01"},
        {"status": "ARCHIVED"},
    ],
)
def test_patch_rejects_locked_fields(me, payload):
    category = global_category(me, "Lainnya", "EXPENSE")
    budget = new_budget(me, [limit_line(category, 1_000)])

    assert patch(me, budget["id"], payload).status_code == 422
    assert me.get(f"{BUDGETS}/{budget['id']}").json() == budget


def test_patch_requires_a_real_change(me):
    category = global_category(me, "Lainnya", "EXPENSE")
    budget = new_budget(me, [limit_line(category, 1_000)])

    assert patch(me, budget["id"], {}).status_code == 422
    assert patch(me, budget["id"], {"name": None}).status_code == 422


def test_archive_flow(me):
    category = global_category(me, "Lainnya", "EXPENSE")
    budget = new_budget(me, [limit_line(category, 1_000)])
    url = f"{BUDGETS}/{budget['id']}/archive"

    first = me.post(url, headers=csrf_headers(me))
    second = me.post(url, headers=csrf_headers(me))
    edit = patch(me, budget["id"], {"name": "Baru"})

    assert first.status_code == 200
    assert first.json()["status"] == "ARCHIVED"
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "budget_already_archived"
    assert edit.status_code == 409
    assert edit.json()["error"]["code"] == "budget_archived"
    assert me.get(f"{BUDGETS}/{budget['id']}").status_code == 200
    assert me.get(BUDGETS).json()["total"] == 0
    assert me.get(BUDGETS, params={"status": "archived"}).json()["total"] == 1


# ---------- realisasi ----------


def test_progress_numbers_and_the_advisory_limit(me):
    wallet = new_wallet(me)
    fund(me, wallet["id"], 1_000_000)
    kopi = new_category(me, "Kopi", "EXPENSE")
    budget = new_budget(me, [limit_line(kopi, 300_000)])
    posted = new_draft(
        me, wallet["id"], "EXPENSE", 240_000,
        occurred_at="2026-11-24T08:00:00Z", category_id=kopi["id"],
    )
    assert post_tx(me, posted["id"]).status_code == 200
    pending = new_draft(
        me, wallet["id"], "EXPENSE", 100_000,
        occurred_at="2026-11-24T09:00:00Z", category_id=kopi["id"],
    )

    data = progress(me, budget["id"])

    assert data["timezone"] == "Asia/Makassar"
    assert data["period_start_utc"] == "2026-10-31T16:00:00Z"
    assert data["period_end_utc"] == "2026-11-30T16:00:00Z"
    line = item(data, "Kopi")
    assert (line["limit"], line["spent"], line["draft_amount"]) == (
        300_000, 240_000, 100_000,
    )
    assert (line["remaining"], line["percent_used"], line["status"]) == (
        60_000, 80, "WARNING",
    )
    assert data["totals"]["spent"] == 240_000

    # Melebihi batas hanya peringatan: posting tetap diterima
    assert post_tx(me, pending["id"]).status_code == 200
    after = item(progress(me, budget["id"]), "Kopi")
    assert (after["spent"], after["remaining"], after["status"]) == (
        340_000, -40_000, "EXCEEDED",
    )


def test_progress_follows_the_user_timezone(me):
    wallet = new_wallet(me)
    fund(me, wallet["id"], 100_000)
    kopi = new_category(me, "Kopi", "EXPENSE")
    budget = new_budget(me, [limit_line(kopi, 100_000)])
    late = new_draft(
        me, wallet["id"], "EXPENSE", 10_000,
        occurred_at="2026-11-30T20:00:00Z", category_id=kopi["id"],
    )
    assert post_tx(me, late["id"]).status_code == 200

    # 20.00 UTC adalah 04.00 tanggal 1 Desember di Makassar: di luar periode
    assert item(progress(me, budget["id"]), "Kopi")["spent"] == 0

    switched = me.patch(
        ME, json={"timezone": "UTC"}, headers=csrf_headers(me)
    )
    assert switched.status_code == 200
    data = progress(me, budget["id"])
    assert item(data, "Kopi")["spent"] == 10_000
    assert data["period_start_utc"] == "2026-11-01T00:00:00Z"