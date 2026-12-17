import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from app.db.session import Base
from app.db.sql import sql_in
from app.modules.budget.enums import BudgetPeriodType, BudgetStatus


class Budget(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "budgets"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False)
    # Tanggal kalender lokal pengguna; akhir inklusif
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="IDR", server_default=text("'IDR'")
    )
    status: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=BudgetStatus.ACTIVE.value,
        server_default=text("'ACTIVE'"),
    )

    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_budgets_id_user_id"),
        CheckConstraint(
            "length(btrim(name)) > 0 AND name = btrim(name)",
            name="name_trimmed",
        ),
        CheckConstraint(
            sql_in("period_type", BudgetPeriodType), name="period_type_valid"
        ),
        CheckConstraint(sql_in("status", BudgetStatus), name="status_valid"),
        CheckConstraint("currency = 'IDR'", name="currency_idr"),
        CheckConstraint("end_date >= start_date", name="dates_ordered"),
        CheckConstraint(
            "end_date - start_date <= 365", name="span_at_most_a_year"
        ),
        # Bagian 8.7
        Index(
            "ix_budgets_user_id_start_date_end_date",
            "user_id",
            "start_date",
            "end_date",
        ),
    )


class BudgetCategory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "budget_categories"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # FK composite (lihat __table_args__)
    budget_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    amount_limit: Mapped[Decimal] = mapped_column(
        Numeric(20, 0), nullable=False
    )

    __table_args__ = (
        # Anggaran hanya boleh milik budget dari pengguna yang sama
        ForeignKeyConstraint(
            ["budget_id", "user_id"],
            ["budgets.id", "budgets.user_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "budget_id",
            "category_id",
            name="uq_budget_categories_budget_id_category_id",
        ),
        CheckConstraint(
            "amount_limit > 0 AND amount_limit <= 999999999999999",
            name="limit_in_range",
        ),
        Index(
            "ix_budget_categories_user_id_category_id",
            "user_id",
            "category_id",
        ),
        Index("ix_budget_categories_budget_id", "budget_id"),
    )