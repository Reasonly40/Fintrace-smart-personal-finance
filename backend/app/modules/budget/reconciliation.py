import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, aliased

from app.modules.budget import service
from app.modules.financial_core.models import (
    LedgerAccount,
    LedgerEntry,
    Transaction,
)


@dataclass(frozen=True)
class CategoryMismatch:
    category_id: uuid.UUID
    reported: int  # realisasi menurut progres (header transaksi)
    ledger: int  # realisasi menurut baris jurnal


@dataclass(frozen=True)
class BudgetReconciliation:
    reported_total: int
    ledger_total: int
    mismatches: tuple[CategoryMismatch, ...]

    @property
    def is_consistent(self) -> bool:
        return not self.mismatches and self.reported_total == self.ledger_total


def ledger_spending_by_category(
    db: Session,
    *,
    user_id: uuid.UUID,
    category_ids: list[uuid.UUID],
    begin: datetime,
    finish: datetime,
) -> dict[uuid.UUID, int]:
    """Pengeluaran bersih per kategori menurut baris jurnal akun Expense.

    Baris jurnal reversal dihitung ke kategori dan tanggal transaksi
    asalnya, sehingga ia menetralkan pengeluaran yang dibalik."""
    original = aliased(Transaction)
    category = func.coalesce(original.category_id, Transaction.category_id)
    effective_at = func.coalesce(original.occurred_at, Transaction.occurred_at)
    signed = case(
        (LedgerEntry.entry_type == "DEBIT", LedgerEntry.amount),
        else_=-LedgerEntry.amount,
    )
    rows = db.execute(
        select(category, func.coalesce(func.sum(signed), 0))
        .select_from(LedgerEntry)
        .join(LedgerAccount, LedgerAccount.id == LedgerEntry.account_id)
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .outerjoin(original, original.id == Transaction.reversal_of_id)
        .where(
            LedgerEntry.user_id == user_id,
            LedgerAccount.account_type == "EXPENSE",
            effective_at >= begin,
            effective_at < finish,
            category.in_(category_ids),
        )
        .group_by(category)
    ).all()
    return {category_id: int(total) for category_id, total in rows}


def reconcile_budget(
    db: Session,
    *,
    user_id: uuid.UUID,
    budget_id: uuid.UUID,
    timezone: str,
) -> BudgetReconciliation:
    """Bandingkan realisasi budget dengan jurnal ledger, per kategori."""
    progress = service.get_progress(
        db, user_id=user_id, budget_id=budget_id, timezone=timezone
    )
    category_ids = [item.category.id for item in progress.items]
    ledger = ledger_spending_by_category(
        db,
        user_id=user_id,
        category_ids=category_ids,
        begin=progress.period_start_utc,
        finish=progress.period_end_utc,
    )
    mismatches = [
        CategoryMismatch(
            category_id=item.category.id,
            reported=item.spent,
            ledger=ledger.get(item.category.id, 0),
        )
        for item in progress.items
        if ledger.get(item.category.id, 0) != item.spent
    ]
    return BudgetReconciliation(
        reported_total=progress.total_spent,
        ledger_total=sum(ledger.get(cid, 0) for cid in category_ids),
        mismatches=tuple(mismatches),
    )