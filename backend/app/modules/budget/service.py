import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.timezones import date_range_to_utc
from app.modules.budget.enums import (
    BudgetPeriodType,
    BudgetStatus,
    ProgressStatus,
)
from app.modules.budget.errors import (
    BudgetAlreadyArchivedError,
    BudgetArchivedError,
    BudgetNotFoundError,
    BudgetOverlapError,
    CategoryNotBudgetableError,
)
from app.modules.budget.models import Budget, BudgetCategory
from app.modules.budget.periods import resolve_period
from app.modules.budget.progress import percent_used, progress_status
from app.modules.classification import service as category_service
from app.modules.classification.errors import CategoryInactiveError
from app.modules.classification.models import Category
from app.modules.financial_core.models import Transaction
from app.modules.operations import audit

StatusFilter = Literal["active", "archived", "all"]


@dataclass(frozen=True)
class BudgetSummary:
    budget: Budget
    total_limit: int
    category_count: int


@dataclass(frozen=True)
class CategoryProgress:
    category: Category
    limit: int
    spent: int
    draft_amount: int

    @property
    def remaining(self) -> int:
        return self.limit - self.spent

    @property
    def percent_used(self) -> int:
        return percent_used(self.spent, self.limit)

    @property
    def status(self) -> ProgressStatus:
        return progress_status(self.spent, self.limit)


@dataclass(frozen=True)
class BudgetProgress:
    budget: Budget
    timezone: str
    period_start_utc: datetime
    period_end_utc: datetime  # eksklusif
    items: list[CategoryProgress]

    @property
    def total_limit(self) -> int:
        return sum(item.limit for item in self.items)

    @property
    def total_spent(self) -> int:
        return sum(item.spent for item in self.items)

    @property
    def total_draft(self) -> int:
        return sum(item.draft_amount for item in self.items)

    @property
    def total_remaining(self) -> int:
        return self.total_limit - self.total_spent

    @property
    def total_percent(self) -> int:
        return percent_used(self.total_spent, self.total_limit)

    @property
    def total_status(self) -> ProgressStatus:
        return progress_status(self.total_spent, self.total_limit)


# ---------- baca ----------


def get_budget(
    db: Session,
    *,
    user_id: uuid.UUID,
    budget_id: uuid.UUID,
    for_update: bool = False,
) -> Budget:
    """Budget milik user. Budget orang lain sama saja dengan budget yang
    tidak ada."""
    query = select(Budget).where(
        Budget.id == budget_id, Budget.user_id == user_id
    )
    if for_update:
        query = query.with_for_update()
    budget = db.execute(query).scalar_one_or_none()
    if budget is None:
        raise BudgetNotFoundError()
    return budget


def get_budget_lines(
    db: Session, *, user_id: uuid.UUID, budget_id: uuid.UUID
) -> list[tuple[BudgetCategory, Category]]:
    rows = db.execute(
        select(BudgetCategory, Category)
        .join(Category, Category.id == BudgetCategory.category_id)
        .where(
            BudgetCategory.budget_id == budget_id,
            BudgetCategory.user_id == user_id,
        )
        .order_by(Category.name_key, Category.id)
    ).all()
    return [(line, category) for line, category in rows]


def list_budgets(
    db: Session,
    *,
    user_id: uuid.UUID,
    status: StatusFilter = "active",
    period_type: BudgetPeriodType | None = None,
    active_on: date | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[BudgetSummary], int]:
    conditions = [Budget.user_id == user_id]
    if status == "active":
        conditions.append(Budget.status == BudgetStatus.ACTIVE.value)
    elif status == "archived":
        conditions.append(Budget.status == BudgetStatus.ARCHIVED.value)
    if period_type is not None:
        conditions.append(Budget.period_type == period_type.value)
    if active_on is not None:
        conditions.append(Budget.start_date <= active_on)
        conditions.append(Budget.end_date >= active_on)

    total = db.execute(
        select(func.count()).select_from(Budget).where(*conditions)
    ).scalar_one()

    sums = (
        select(
            BudgetCategory.budget_id.label("budget_id"),
            func.count().label("lines"),
            func.coalesce(func.sum(BudgetCategory.amount_limit), 0).label(
                "limit_sum"
            ),
        )
        .group_by(BudgetCategory.budget_id)
        .subquery()
    )
    rows = db.execute(
        select(
            Budget,
            func.coalesce(sums.c.lines, 0),
            func.coalesce(sums.c.limit_sum, 0),
        )
        .outerjoin(sums, sums.c.budget_id == Budget.id)
        .where(*conditions)
        .order_by(Budget.start_date.desc(), Budget.name, Budget.id)
        .limit(limit)
        .offset((page - 1) * limit)
    ).all()
    return (
        [
            BudgetSummary(budget, total_limit=int(limit_sum), category_count=int(n))
            for budget, n, limit_sum in rows
        ],
        total,
    )


# ---------- aturan ----------


def _check_budgetable(
    db: Session, *, user_id: uuid.UUID, category_id: uuid.UUID
) -> Category:
    # Kategori milik orang lain sama saja dengan kategori yang tidak ada
    category = category_service.get_category(
        db, user_id=user_id, category_id=category_id
    )
    if category.category_type != "EXPENSE":
        raise CategoryNotBudgetableError()
    if not category.is_active:
        raise CategoryInactiveError(
            "Kategori diarsipkan dan tidak bisa dianggarkan."
        )
    return category


def _ensure_no_overlap(
    db: Session,
    *,
    user_id: uuid.UUID,
    category_ids: list[uuid.UUID],
    start: date,
    end: date,
    exclude_budget_id: uuid.UUID | None = None,
) -> None:
    """Pemeriksaan ramah di service. Trigger database tetap menjadi penjaga
    terakhir bila dua permintaan datang bersamaan."""
    if not category_ids:
        return
    conditions = [
        BudgetCategory.user_id == user_id,
        BudgetCategory.category_id.in_(category_ids),
        Budget.status == BudgetStatus.ACTIVE.value,
        Budget.start_date <= end,
        Budget.end_date >= start,
    ]
    if exclude_budget_id is not None:
        conditions.append(Budget.id != exclude_budget_id)
    row = db.execute(
        select(Budget.name)
        .join(BudgetCategory, BudgetCategory.budget_id == Budget.id)
        .where(*conditions)
        .limit(1)
    ).first()
    if row is not None:
        raise BudgetOverlapError(
            f"Periode budget tumpang tindih dengan budget '{row[0]}' "
            "untuk kategori yang sama."
        )


def _map_integrity_error(exc: IntegrityError) -> None:
    if "overlap" in str(exc.orig):
        raise BudgetOverlapError() from exc
    raise exc


# ---------- tulis ----------


def create_budget(
    db: Session,
    *,
    user_id: uuid.UUID,
    name: str,
    period_type: BudgetPeriodType,
    start_date: date,
    end_date: date | None,
    categories: list[tuple[uuid.UUID, int]],
    ip_address: str | None = None,
) -> Budget:
    start, end = resolve_period(period_type, start_date, end_date)
    for category_id, _ in categories:
        _check_budgetable(db, user_id=user_id, category_id=category_id)
    _ensure_no_overlap(
        db,
        user_id=user_id,
        category_ids=[category_id for category_id, _ in categories],
        start=start,
        end=end,
    )

    budget = Budget(
        user_id=user_id,
        name=name,
        period_type=period_type.value,
        start_date=start,
        end_date=end,
    )
    try:
        db.add(budget)
        db.flush()
        for category_id, limit in categories:
            db.add(
                BudgetCategory(
                    user_id=user_id,
                    budget_id=budget.id,
                    category_id=category_id,
                    amount_limit=Decimal(limit),
                )
            )
            db.flush()
        audit.record(
            db,
            user_id=user_id,
            action=audit.AuditAction.BUDGET_CREATED,
            resource_type="budget",
            resource_id=budget.id,
            metadata={
                "period_type": period_type.value,
                "category_count": len(categories),
            },
            ip_address=ip_address,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _map_integrity_error(exc)
    except Exception:
        db.rollback()
        raise
    db.refresh(budget)
    return budget


def _replace_categories(
    db: Session, *, budget: Budget, wanted: list[dict[str, Any]]
) -> bool:
    """Samakan daftar kategori budget dengan `wanted`. True bila berubah."""
    existing = {
        line.category_id: line
        for line in db.execute(
            select(BudgetCategory).where(BudgetCategory.budget_id == budget.id)
        ).scalars()
    }
    wanted_map = {item["category_id"]: item["amount_limit"] for item in wanted}
    changed = False

    for category_id, line in existing.items():
        if category_id not in wanted_map:
            db.delete(line)
            changed = True
    for category_id, limit in wanted_map.items():
        line = existing.get(category_id)
        if line is not None and int(line.amount_limit) != limit:
            line.amount_limit = Decimal(limit)
            changed = True

    added = [cid for cid in wanted_map if cid not in existing]
    for category_id in added:
        _check_budgetable(db, user_id=budget.user_id, category_id=category_id)
    _ensure_no_overlap(
        db,
        user_id=budget.user_id,
        category_ids=added,
        start=budget.start_date,
        end=budget.end_date,
        exclude_budget_id=budget.id,
    )
    db.flush()  # terapkan penghapusan dan perubahan batas lebih dulu
    for category_id in added:
        db.add(
            BudgetCategory(
                user_id=budget.user_id,
                budget_id=budget.id,
                category_id=category_id,
                amount_limit=Decimal(wanted_map[category_id]),
            )
        )
        changed = True
    db.flush()
    return changed


def update_budget(
    db: Session,
    *,
    user_id: uuid.UUID,
    budget_id: uuid.UUID,
    changes: dict[str, Any],
    ip_address: str | None = None,
) -> Budget:
    budget = get_budget(
        db, user_id=user_id, budget_id=budget_id, for_update=True
    )
    if budget.status != BudgetStatus.ACTIVE:
        raise BudgetArchivedError()

    changed: list[str] = []
    try:
        if "name" in changes and changes["name"] != budget.name:
            budget.name = changes["name"]
            changed.append("name")
        if "categories" in changes and _replace_categories(
            db, budget=budget, wanted=changes["categories"]
        ):
            changed.append("categories")
        if changed:
            audit.record(
                db,
                user_id=user_id,
                action=audit.AuditAction.BUDGET_UPDATED,
                resource_type="budget",
                resource_id=budget.id,
                metadata={"fields": changed},
                ip_address=ip_address,
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _map_integrity_error(exc)
    except Exception:
        db.rollback()
        raise
    db.refresh(budget)
    return budget


def archive_budget(
    db: Session,
    *,
    user_id: uuid.UUID,
    budget_id: uuid.UUID,
    ip_address: str | None = None,
) -> Budget:
    budget = get_budget(
        db, user_id=user_id, budget_id=budget_id, for_update=True
    )
    if budget.status != BudgetStatus.ACTIVE:
        raise BudgetAlreadyArchivedError()
    try:
        budget.status = BudgetStatus.ARCHIVED.value
        audit.record(
            db,
            user_id=user_id,
            action=audit.AuditAction.BUDGET_ARCHIVED,
            resource_type="budget",
            resource_id=budget.id,
            ip_address=ip_address,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(budget)
    return budget


# ---------- realisasi ----------


def get_progress(
    db: Session,
    *,
    user_id: uuid.UUID,
    budget_id: uuid.UUID,
    timezone: str,
) -> BudgetProgress:
    """Realisasi budget: expense POSTED pada kategori budget dalam periode.

    Tanggal lokal budget diubah ke rentang UTC memakai zona waktu pengguna.
    Expense yang sudah REVERSED tidak dihitung, jadi reversal menetralkan
    realisasi dengan sendirinya. Draft dilaporkan terpisah."""
    budget = get_budget(db, user_id=user_id, budget_id=budget_id)
    lines = get_budget_lines(db, user_id=user_id, budget_id=budget_id)
    begin, finish = date_range_to_utc(
        budget.start_date, budget.end_date, timezone
    )

    rows = db.execute(
        select(
            Transaction.category_id,
            Transaction.status,
            func.coalesce(func.sum(Transaction.amount), 0),
        )
        .where(
            Transaction.user_id == user_id,
            Transaction.transaction_type == "EXPENSE",
            Transaction.status.in_(["POSTED", "DRAFT"]),
            Transaction.category_id.in_([c.id for _, c in lines]),
            Transaction.occurred_at >= begin,
            Transaction.occurred_at < finish,
        )
        .group_by(Transaction.category_id, Transaction.status)
    ).all()
    spent: dict[uuid.UUID, int] = {}
    drafts: dict[uuid.UUID, int] = {}
    for category_id, status, total in rows:
        (spent if status == "POSTED" else drafts)[category_id] = int(total)

    return BudgetProgress(
        budget=budget,
        timezone=timezone,
        period_start_utc=begin,
        period_end_utc=finish,
        items=[
            CategoryProgress(
                category=category,
                limit=int(line.amount_limit),
                spent=spent.get(category.id, 0),
                draft_amount=drafts.get(category.id, 0),
            )
            for line, category in lines
        ],
    )