import uuid
from datetime import date, datetime
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.core.money import Rupiah
from app.modules.budget.enums import (
    BudgetPeriodType,
    BudgetStatus,
    ProgressStatus,
)


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Nama tidak boleh kosong.")
    return value


class BudgetCategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID
    amount_limit: Rupiah


def _unique(items: list[BudgetCategoryInput]) -> list[BudgetCategoryInput]:
    if len({item.category_id for item in items}) != len(items):
        raise ValueError("Kategori tidak boleh diulang dalam satu budget.")
    return items


class BudgetCreate(BaseModel):
    # Field asing (user_id, status, ...) ditolak, bukan diabaikan
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    period_type: BudgetPeriodType
    # WEEKLY, MONTHLY, YEARLY: tanggal mana pun di dalam periode.
    # CUSTOM: awal periode, dan end_date wajib.
    start_date: date
    end_date: date | None = None
    categories: list[BudgetCategoryInput] = Field(min_length=1, max_length=50)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("categories")
    @classmethod
    def unique_categories(
        cls, value: list[BudgetCategoryInput]
    ) -> list[BudgetCategoryInput]:
        return _unique(value)


class BudgetUpdate(BaseModel):
    """PATCH: periode, tipe, dan status tidak bisa diubah. Bila `categories`
    dikirim, daftarnya menggantikan seluruh daftar lama."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    categories: list[BudgetCategoryInput] | None = Field(
        default=None, min_length=1, max_length=50
    )

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Nama tidak boleh dikosongkan.")
        return _clean_name(value)

    @field_validator("categories")
    @classmethod
    def unique_categories(
        cls, value: list[BudgetCategoryInput] | None
    ) -> list[BudgetCategoryInput]:
        if value is None:
            raise ValueError("Daftar kategori tidak boleh null.")
        return _unique(value)

    @model_validator(mode="after")
    def require_a_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Minimal satu field harus diisi.")
        return self


class CategoryBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    icon: str | None
    color: str | None
    is_active: bool


class BudgetCategoryResponse(BaseModel):
    category: CategoryBrief
    amount_limit: int


class BudgetResponse(BaseModel):
    """user_id sengaja tidak ada."""

    id: uuid.UUID
    name: str
    period_type: BudgetPeriodType
    start_date: date
    end_date: date
    currency: str
    status: BudgetStatus
    total_limit: int
    category_count: int
    created_at: datetime
    updated_at: datetime


class BudgetDetailResponse(BudgetResponse):
    categories: list[BudgetCategoryResponse]


class ProgressItemResponse(BaseModel):
    category: CategoryBrief
    limit: int
    spent: int
    draft_amount: int
    remaining: int
    percent_used: int
    status: ProgressStatus


class ProgressTotalsResponse(BaseModel):
    limit: int
    spent: int
    draft_amount: int
    remaining: int
    percent_used: int
    status: ProgressStatus


class BudgetProgressResponse(BaseModel):
    budget: BudgetResponse
    timezone: str
    period_start_utc: datetime
    period_end_utc: datetime  # eksklusif
    items: list[ProgressItemResponse]
    totals: ProgressTotalsResponse