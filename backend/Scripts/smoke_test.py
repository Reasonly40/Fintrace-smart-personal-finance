"""Uji asap end-to-end terhadap server yang sedang berjalan.

    uvicorn app.main:app              # terminal 1 (folder backend)
    python scripts/smoke_test.py      # terminal 2 (venv aktif)

Setiap kali dijalankan skrip mendaftarkan akun baru (smoke-xxxx@example.com)
dan menjalankan seluruh alur. Akun dan transaksinya tertinggal di database
pengembangan; itu disengaja karena jurnal keuangan tidak bisa dihapus.
"""

import argparse
import sys
import traceback
import uuid

import httpx

API = "/api/v1"
PASSWORD = "kata-sandi-smoke-123"
OCCURRED = "2026-11-24T08:00:00Z"


class Smoke:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.client = httpx.Client(base_url=base_url, timeout=30)
        self.results: list[tuple[bool, str]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.results.append((condition, name))
        mark = "PASS" if condition else "FAIL"
        suffix = f"\n        -> {detail[:300]}" if detail and not condition else ""
        print(f"[{mark}] {name}{suffix}")
        return condition

    def call(self, method, path, *, json=None, key=None, headers=None):
        merged = dict(headers or {})
        if method != "GET":
            merged["X-CSRF-Token"] = self.client.cookies.get("fintrace_csrf") or ""
        if key:
            merged["Idempotency-Key"] = key
        return self.client.request(method, path, json=json, headers=merged)

    def error_code(self, response) -> str:
        try:
            return response.json()["error"]["code"]
        except Exception:
            return f"(tanpa error.code: {response.status_code})"

    def finish(self) -> int:
        failed = [name for ok, name in self.results if not ok]
        print(f"\n{len(self.results) - len(failed)} lulus, {len(failed)} gagal")
        for name in failed:
            print(f"  GAGAL: {name}")
        return 1 if failed else 0


def run(base_url: str) -> int:
    s = Smoke(base_url)
    email = f"smoke-{uuid.uuid4().hex[:10]}@example.com"

    def balance(wallet_id: str) -> int:
        return s.call("GET", f"{API}/wallets/{wallet_id}").json()["balance"]

    def new_key() -> str:
        return f"smoke-{uuid.uuid4().hex}"

    def draft(kind, wallet_id, amount, **extra):
        body = {
            "transaction_type": kind,
            "wallet_id": wallet_id,
            "amount": amount,
            "occurred_at": OCCURRED,
            **extra,
        }
        return s.call("POST", f"{API}/transactions", json=body)

    def post(tx_id, key=None):
        return s.call("POST", f"{API}/transactions/{tx_id}/post", key=key or new_key())

    # ---- kesehatan dan akses tanpa login ----
    r = s.call("GET", "/health")
    s.check("GET /health", r.status_code == 200, r.text)
    r = s.call("GET", "/health/ready")
    s.check("GET /health/ready (database ok)", r.status_code == 200, r.text)
    anon = httpx.Client(base_url=base_url, timeout=30)
    s.check(
        "tanpa login ditolak (401)",
        anon.get(f"{API}/wallets").status_code == 401,
    )

    # ---- registrasi dan login ----
    r = s.call(
        "POST",
        f"{API}/auth/register",
        json={"email": email, "password": PASSWORD, "full_name": "Smoke Test"},
    )
    s.check("register 201", r.status_code == 201, r.text)
    r = s.call("POST", f"{API}/auth/login", json={"email": email, "password": PASSWORD})
    if not s.check("login 200", r.status_code == 200, r.text):
        return s.finish()
    me = s.call("GET", f"{API}/auth/me").json()
    s.check(
        "me: email dan zona waktu bawaan",
        me.get("email") == email and me.get("timezone") == "Asia/Makassar",
        str(me),
    )

    # ---- wallet ----
    r = s.call(
        "POST", f"{API}/wallets", json={"name": "Smoke BCA", "wallet_type": "BANK"}
    )
    bca = r.json()
    s.check(
        "buat wallet BCA (saldo 0)",
        r.status_code == 201 and bca["balance"] == 0,
        r.text,
    )
    r = s.call(
        "POST",
        f"{API}/wallets",
        json={"name": "Smoke Dana", "wallet_type": "E_WALLET"},
    )
    dana = r.json()
    s.check("buat wallet Dana", r.status_code == 201, r.text)

    # ---- kategori ----
    r = s.call("GET", f"{API}/categories?limit=100")
    s.check("16 kategori bawaan", r.json().get("total") == 16, r.text)
    r = s.call("GET", f"{API}/categories?q=Lainnya&type=EXPENSE")
    lainnya = r.json()["items"][0]
    r = s.call(
        "POST",
        f"{API}/categories",
        json={"name": "Kopi Smoke", "category_type": "EXPENSE"},
    )
    kopi = r.json()
    s.check("buat kategori personal", r.status_code == 201, r.text)
    r = s.call(
        "POST",
        f"{API}/categories",
        json={"name": "KOPI SMOKE", "category_type": "EXPENSE"},
    )
    s.check(
        "nama kategori ganda ditolak",
        r.status_code == 409 and s.error_code(r) == "category_name_taken",
        r.text,
    )
    r = s.call("PATCH", f"{API}/categories/{lainnya['id']}", json={"name": "X"})
    s.check(
        "kategori bawaan baca-saja (403)",
        r.status_code == 403 and s.error_code(r) == "category_read_only",
        r.text,
    )

    # ---- income dan posting idempoten ----
    r = draft("INCOME", bca["id"], 1_000_000, description="Gaji smoke")
    income = r.json()
    s.check(
        "draft income", r.status_code == 201 and income["status"] == "DRAFT", r.text
    )
    key = new_key()
    r1 = post(income["id"], key)
    s.check(
        "posting income",
        r1.status_code == 200 and r1.json()["status"] == "POSTED",
        r1.text,
    )
    r2 = post(income["id"], key)
    s.check(
        "posting ulang dengan key sama = replay",
        r2.status_code == 200 and r2.headers.get("idempotent-replay") == "true",
        r2.text,
    )
    s.check("saldo BCA 1.000.000 (tidak berlipat)", balance(bca["id"]) == 1_000_000)

    # ---- expense dan kategori ----
    r = draft("EXPENSE", bca["id"], 250_000)
    s.check(
        "expense tanpa kategori ditolak",
        r.status_code == 422 and s.error_code(r) == "category_required",
        r.text,
    )
    r = draft("EXPENSE", bca["id"], 250_000, category_id=kopi["id"])
    expense = r.json()
    s.check("draft expense berkategori", r.status_code == 201, r.text)
    r = post(expense["id"])
    s.check("posting expense", r.status_code == 200, r.text)
    s.check("saldo BCA 750.000", balance(bca["id"]) == 750_000)

    r = draft("EXPENSE", bca["id"], 5_000_000, category_id=kopi["id"])
    big = r.json()
    r = post(big["id"])
    s.check(
        "expense melebihi saldo ditolak",
        r.status_code == 409 and s.error_code(r) == "insufficient_balance",
        r.text,
    )
    s.check("saldo tetap 750.000", balance(bca["id"]) == 750_000)

    # ---- ganti kategori transaksi POSTED ----
    r = s.call(
        "PATCH",
        f"{API}/transactions/{expense['id']}",
        json={"category_id": lainnya["id"]},
    )
    s.check(
        "ganti kategori transaksi POSTED",
        r.status_code == 200 and r.json()["category"]["name"] == "Lainnya",
        r.text,
    )
    s.check("saldo tidak berubah oleh ganti kategori", balance(bca["id"]) == 750_000)
    r = s.call("PATCH", f"{API}/transactions/{expense['id']}", json={"amount": 1})
    s.check("nominal terkunci (422)", r.status_code == 422, r.text)

    # ---- transfer ----
    r = s.call(
        "POST",
        f"{API}/transactions",
        json={
            "transaction_type": "TRANSFER",
            "from_wallet_id": bca["id"],
            "to_wallet_id": dana["id"],
            "amount": 100_000,
            "occurred_at": OCCURRED,
        },
    )
    transfer = r.json()
    s.check("draft transfer", r.status_code == 201, r.text)
    r = post(transfer["id"])
    s.check("posting transfer", r.status_code == 200, r.text)
    s.check(
        "saldo BCA 650.000 dan Dana 100.000",
        balance(bca["id"]) == 650_000 and balance(dana["id"]) == 100_000,
    )

    # ---- reversal ----
    r = s.call(
        "POST",
        f"{API}/transactions/{expense['id']}/reverse",
        json={"reason": "Uji reversal smoke"},
        key=new_key(),
    )
    body = r.json() if r.status_code == 200 else {}
    s.check(
        "reversal expense",
        r.status_code == 200 and body["original"]["status"] == "REVERSED",
        r.text,
    )
    s.check(
        "reversal bertanggal sama dengan transaksi asli",
        bool(body)
        and body["reversal"]["occurred_at"] == body["original"]["occurred_at"],
    )
    s.check("saldo BCA kembali 900.000", balance(bca["id"]) == 900_000)
    r = s.call(
        "POST",
        f"{API}/transactions/{expense['id']}/reverse",
        json={"reason": "Ulang"},
        key=new_key(),
    )
    s.check(
        "reversal kedua ditolak",
        r.status_code == 409 and s.error_code(r) == "transaction_already_reversed",
        r.text,
    )

    # ---- budget ----
    r = s.call(
        "POST",
        f"{API}/budgets",
        json={
            "name": "Budget November",
            "period_type": "MONTHLY",
            "start_date": "2026-11-10",
            "categories": [
                {"category_id": kopi["id"], "amount_limit": 300_000},
                {"category_id": lainnya["id"], "amount_limit": 500_000},
            ],
        },
    )
    budget = r.json() if r.status_code == 201 else {}
    ok = s.check(
        "buat budget bulanan (periode dihitung server)",
        r.status_code == 201
        and budget.get("start_date") == "2026-11-01"
        and budget.get("end_date") == "2026-11-30"
        and budget.get("total_limit") == 800_000,
        r.text,
    )
    if not ok:
        return s.finish()

    def budget_progress():
        return s.call("GET", f"{API}/budgets/{budget['id']}/progress").json()

    def line(data, name):
        return next(i for i in data["items"] if i["category"]["name"] == name)

    data = budget_progress()
    s.check(
        "progres awal: expense yang sudah direversal tidak dihitung",
        line(data, "Kopi Smoke")["spent"] == 0 and line(data, "Lainnya")["spent"] == 0,
        str(data),
    )

    r = draft("EXPENSE", bca["id"], 240_000, category_id=kopi["id"])
    kopi_expense = r.json()
    s.check("posting expense kopi 240.000", post(kopi_expense["id"]).status_code == 200)
    line_kopi = line(budget_progress(), "Kopi Smoke")
    s.check(
        "progres: 240.000 dari 300.000 = 80 persen, WARNING",
        line_kopi["spent"] == 240_000
        and line_kopi["percent_used"] == 80
        and line_kopi["status"] == "WARNING",
        str(line_kopi),
    )

    r = draft("EXPENSE", bca["id"], 100_000, category_id=kopi["id"])
    pending = r.json()
    line_kopi = line(budget_progress(), "Kopi Smoke")
    s.check(
        "draft dilaporkan terpisah dan tidak masuk realisasi",
        line_kopi["draft_amount"] == 100_000 and line_kopi["spent"] == 240_000,
        str(line_kopi),
    )
    r = post(pending["id"])
    s.check(
        "posting di atas batas tetap diterima (hanya peringatan)",
        r.status_code == 200,
        r.text,
    )
    line_kopi = line(budget_progress(), "Kopi Smoke")
    s.check(
        "progres: EXCEEDED dengan sisa negatif",
        line_kopi["status"] == "EXCEEDED" and line_kopi["remaining"] == -40_000,
        str(line_kopi),
    )
    s.check("saldo BCA 560.000", balance(bca["id"]) == 560_000)

    r = s.call(
        "POST",
        f"{API}/budgets",
        json={
            "name": "Tumpang",
            "period_type": "MONTHLY",
            "start_date": "2026-11-20",
            "categories": [{"category_id": kopi["id"], "amount_limit": 1_000}],
        },
    )
    s.check(
        "budget tumpang tindih ditolak",
        r.status_code == 409 and s.error_code(r) == "budget_period_overlap",
        r.text,
    )

    r = s.call(
        "PATCH",
        f"{API}/budgets/{budget['id']}",
        json={
            "name": "Budget November (revisi)",
            "categories": [
                {"category_id": kopi["id"], "amount_limit": 400_000},
                {"category_id": lainnya["id"], "amount_limit": 500_000},
            ],
        },
    )
    s.check("ubah nama dan batas budget", r.status_code == 200, r.text)
    line_kopi = line(budget_progress(), "Kopi Smoke")
    s.check(
        "setelah batas naik: 85 persen, WARNING",
        line_kopi["percent_used"] == 85 and line_kopi["status"] == "WARNING",
        str(line_kopi),
    )

    r = s.call("POST", f"{API}/budgets/{budget['id']}/archive")
    s.check("arsipkan budget", r.status_code == 200, r.text)
    r = s.call("PATCH", f"{API}/budgets/{budget['id']}", json={"name": "Baru"})
    s.check(
        "budget terarsip tidak bisa diubah",
        r.status_code == 409 and s.error_code(r) == "budget_archived",
        r.text,
    )
    r = s.call("GET", f"{API}/budgets/{budget['id']}/progress")
    s.check("progres budget terarsip tetap terbaca", r.status_code == 200, r.text)

    # ---- arsip wallet ----
    r = s.call("POST", f"{API}/wallets/{bca['id']}/archive")
    s.check(
        "wallet bersaldo tidak bisa diarsipkan",
        r.status_code == 409 and s.error_code(r) == "wallet_has_balance",
        r.text,
    )

    # ---- filter daftar ----
    r = s.call("GET", f"{API}/transactions?category_id={lainnya['id']}")
    s.check("filter transaksi menurut kategori", r.json().get("total") == 1, r.text)

    # ---- audit ----
    r = s.call("GET", f"{API}/audit-logs?limit=100")
    seen = {item["action"] for item in r.json().get("items", [])}
    expected = {
        "auth.registered",
        "auth.login_succeeded",
        "wallet.created",
        "category.created",
        "transaction.posted",
        "transaction.updated",
        "transaction.reversed",
        "budget.created",
        "budget.updated",
        "budget.archived",
    }
    s.check("jejak audit lengkap", expected <= seen, f"kurang: {expected - seen}")

    # ---- logout ----
    r = s.call("POST", f"{API}/auth/logout")
    s.check("logout 204", r.status_code == 204, r.text)
    r = s.call("GET", f"{API}/wallets")
    s.check("setelah logout: 401", r.status_code == 401, r.text)

    return s.finish()


def main() -> int:
    parser = argparse.ArgumentParser(description="Uji asap Fintrace API")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    try:
        return run(args.base_url)
    except Exception:
        traceback.print_exc()
        print("\nSkrip berhenti karena error tak terduga (server menyala?)")
        return 2


if __name__ == "__main__":
    sys.exit(main())
