import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from sqlalchemy.orm import Session

from app.core.deps import DbSession
from app.core.http import client_ip
from app.core.pagination import Page
from app.modules.budget import service
from app.modules.budget.enums import BudgetPeriodType
from app.modules.budget.models import Budget
from app.modules.budget.schemas import (
    BudgetCategoryResponse,
    BudgetCreate,
    BudgetDetailResponse,
    BudgetProgressResponse,
    BudgetResponse,
    BudgetUpdate,
    CategoryBrief,
    ProgressItemResponse,
    ProgressTotalsResponse,
)
from app.modules.budget.service import BudgetProgress, StatusFilter
from app.modules.identity.dependencies import CurrentUser

router = APIRouter(prefix="/budgets", tags=["budgets"])


def to_budget_response(
    budget: Budget, total_limit: int, category_count: int
) -> BudgetResponse:
    return BudgetResponse(
        id=budget.id,
        name=budget.name,
        period_type=budget.period_type,
        start_date=budget.start_date,
        end_date=budget.end_date,
        currency=budget.currency,
        status=budget.status,
        total_limit=total_limit,
        category_count=category_count,
        created_at=budget.created_at,
        updated_at=budget.updated_at,
    )


def detail(db: Session, budget: Budget) -> BudgetDetailResponse:
    lines = service.get_budget_lines(
        db, user_id=budget.user_id, budget_id=budget.id
    )
    total = sum(int(line.amount_limit) for line, _ in lines)
    base = to_budget_response(budget, total, len(lines)).model_dump()
    return BudgetDetailResponse(
        **base,
        categories=[
            BudgetCategoryResponse(
                category=CategoryBrief.model_validate(category),
                amount_limit=int(line.amount_limit),
            )
            for line, category in lines
        ],
    )


def progress_response(progress: BudgetProgress) -> BudgetProgressResponse:
    return BudgetProgressResponse(
        budget=to_budget_response(
            progress.budget, progress.total_limit, len(progress.items)
        ),
        timezone=progress.timezone,
        period_start_utc=progress.period_start_utc,
        period_end_utc=progress.period_end_utc,
        items=[
            ProgressItemResponse(
                category=CategoryBrief.model_validate(item.category),
                limit=item.limit,
                spent=item.spent,
                draft_amount=item.draft_amount,
                remaining=item.remaining,
                percent_used=item.percent_used,
                status=item.status,
            )
            for item in progress.items
        ],
        totals=ProgressTotalsResponse(
            limit=progress.total_limit,
            spent=progress.total_spent,
            draft_amount=progress.total_draft,
            remaining=progress.total_remaining,
            percent_used=progress.total_percent,
            status=progress.total_status,
        ),
    )


@router.get("", response_model=Page[BudgetResponse])
def list_budgets(
    db: DbSession,
    user: CurrentUser,
    status_filter: Annotated[StatusFilter, Query(alias="status")] = "active",
    period_type: BudgetPeriodType | None = None,
    active_on: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[BudgetResponse]:
    summaries, total = service.list_budgets(
        db,
        user_id=user.id,
        status=status_filter,
        period_type=period_type,
        active_on=active_on,
        page=page,
        limit=limit,
    )
    return Page[BudgetResponse](
        items=[
            to_budget_response(s.budget, s.total_limit, s.category_count)
            for s in summaries
        ],
        page=page,
        limit=limit,
        total=total,
    )


@router.post(
    "", response_model=BudgetDetailResponse, status_code=status.HTTP_201_CREATED
)
def create_budget(
    payload: BudgetCreate,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> BudgetDetailResponse:
    budget = service.create_budget(
        db,
        user_id=user.id,
        name=payload.name,
        period_type=payload.period_type,
        start_date=payload.start_date,
        end_date=payload.end_date,
        categories=[(c.category_id, c.amount_limit) for c in payload.categories],
        ip_address=client_ip(request),
    )
    return detail(db, budget)


@router.get("/{budget_id}", response_model=BudgetDetailResponse)
def get_budget(
    budget_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> BudgetDetailResponse:
    budget = service.get_budget(db, user_id=user.id, budget_id=budget_id)
    return detail(db, budget)


@router.patch("/{budget_id}", response_model=BudgetDetailResponse)
def update_budget(
    budget_id: uuid.UUID,
    payload: BudgetUpdate,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> BudgetDetailResponse:
    budget = service.update_budget(
        db,
        user_id=user.id,
        budget_id=budget_id,
        changes=payload.model_dump(exclude_unset=True),
        ip_address=client_ip(request),
    )
    return detail(db, budget)


@router.post("/{budget_id}/archive", response_model=BudgetDetailResponse)
def archive_budget(
    budget_id: uuid.UUID,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> BudgetDetailResponse:
    budget = service.archive_budget(
        db,
        user_id=user.id,
        budget_id=budget_id,
        ip_address=client_ip(request),
    )
    return detail(db, budget)


@router.get("/{budget_id}/progress", response_model=BudgetProgressResponse)
def get_budget_progress(
    budget_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> BudgetProgressResponse:
    progress = service.get_progress(
        db, user_id=user.id, budget_id=budget_id, timezone=user.timezone
    )
    return progress_response(progress)