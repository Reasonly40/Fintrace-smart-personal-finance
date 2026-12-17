from fastapi.testclient import TestClient

from app.core.config import settings

PASSWORD = "kata-sandi-panjang-1"


def sign_up_and_login(c: TestClient, email: str) -> None:
    response = c.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "full_name": "Nama"},
    )
    assert response.status_code == 201
    response = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200


def csrf_headers(c: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": c.cookies.get(settings.csrf_cookie_name)}


def global_category(c: TestClient, name: str, tx_type: str) -> dict:
    list_res = c.get("/api/v1/categories")
    if list_res.status_code == 200:
        data = list_res.json()
        items = (
            data
            if isinstance(data, list)
            else data.get("items") or data.get("data", [])
        )
        for cat in items:
            if cat.get("name") == name and cat.get("category_type") == tx_type:
                return cat

    response = c.post(
        "/api/v1/categories",
        json={"name": name, "category_type": tx_type},
        headers=csrf_headers(c),
    )
    assert response.status_code in (200, 201), (
        f"{response.status_code}: {response.text}"
    )
    return response.json()
