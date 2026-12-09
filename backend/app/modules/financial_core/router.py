import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.deps import DbSession
from app.core.http import client_ip
from app.core.pagination import Page
from app.modules.classification.models import Category
from app.modules.financial_core import service
from app.modules.financial_core.enums import (
    TransactionStatus,
    TransactionType,
)
from app.modules.financial_core.models import Transaction
from app.modules.financial_core.schemas import (
    CategorySummary,
    EntryResponse,
    ReversalRequest,
    ReversalResponse,
    TransactionCreate,
    TransactionDetailResponse,
    TransactionResponse,
    TransactionUpdate,
)
from app.modules.financial_core.service import TxSortField, TxSortOrder
from app.modules.identity.dependencies import CurrentUser

router = APIRouter(prefix="/transactions", tags=["transactions"])

KEY_PATTERN = r"^[A-Za-z0-9._:-]+$"
IdempotencyKey = Annotated[
    str, Header(min_length=8, max_length=128, pattern=KEY_PATTERN)
]
OptionalIdempotencyKey = Annotated[
    str | None, Header(min_length=8, max_length=128, pattern=KEY_PATTERN)
]


def detail_response(
    db: Session, transaction: Transaction
) -> TransactionDetailResponse:
    rows = service.get_transaction_entries(
        db, user_id=transaction.user_id, transaction_id=transaction.id
    )
    base = TransactionResponse.model_validate(transaction).model_dump()
    category = (
        db.get(Category, transaction.category_id)
        if transaction.category_id
        else None
    )
    return TransactionDetailResponse(
        **base,
        entries=[
            EntryResponse(
                account_id=account.id,
                account_code=account.account_code,
                account_name=account.account_name,
                entry_type=entry.entry_type,
                amount=entry.amount,
            )
            for entry, account in rows
        ],
        reversed_by_id=service.get_reversal_id(
            db, user_id=transaction.user_id, transaction_id=transaction.id
        ),
        category=(
            CategorySummary.model_validate(category) if category else None
        ),
    )


@router.post(
    "",
    response_model=TransactionDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_transaction(
    payload: TransactionCreate,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: OptionalIdempotencyKey = None,
) -> TransactionDetailResponse:
    result = service.create_draft_with_idempotency(
        db,
        user_id=user.id,
        idempotency_key=idempotency_key,
        transaction_type=payload.transaction_type,
        amount=payload.amount,
        occurred_at=payload.occurred_at,
        wallet_id=payload.wallet_id,
        from_wallet_id=payload.from_wallet_id,
        to_wallet_id=payload.to_wallet_id,
        description=payload.description,
        category_id=payload.category_id,
    )
    if result.replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replay"] = "true"
    transaction = service.get_transaction(
        db, user_id=user.id, transaction_id=result.transaction_id
    )
    return detail_response(db, transaction)


@router.get("", response_model=Page[TransactionResponse])
def list_transactions(
    db: DbSession,
    user: CurrentUser,
    wallet_id: uuid.UUID | None = None,
    transaction_type: TransactionType | None = None,
    status_filter: Annotated[
        TransactionStatus | None, Query(alias="status")
    ] = None,
    category_id: uuid.UUID | None = None,
    occurred_from: datetime | None = None,
    occurred_to: datetime | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    sort: TxSortField = "occurred_at",
    order: TxSortOrder = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[TransactionResponse]:
    transactions, total = service.list_transactions(
        db,
        user_id=user.id,
        wallet_id=wallet_id,
        transaction_type=transaction_type,
        status=status_filter,
        category_id=category_id,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        search=q,
        sort=sort,
        order=order,
        page=page,
        limit=limit,
    )
    return Page[TransactionResponse](
        items=[TransactionResponse.model_validate(t) for t in transactions],
        page=page,
        limit=limit,
        total=total,
    )


@router.get("/{transaction_id}", response_model=TransactionDetailResponse)
def get_transaction(
    transaction_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> TransactionDetailResponse:
    transaction = service.get_transaction(
        db, user_id=user.id, transaction_id=transaction_id
    )
    return detail_response(db, transaction)


@router.post("/{transaction_id}/post", response_model=TransactionDetailResponse)
def post_transaction(
    transaction_id: uuid.UUID,
    request: Request,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: IdempotencyKey,
) -> TransactionDetailResponse:
    result = service.post_with_idempotency(
        db,
        user_id=user.id,
        transaction_id=transaction_id,
        idempotency_key=idempotency_key,
        ip_address=client_ip(request),
    )
    if result.replayed:
        response.headers["Idempotent-Replay"] = "true"
    transaction = service.get_transaction(
        db, user_id=user.id, transaction_id=result.transaction_id
    )
    return detail_response(db, transaction)

@router.post("/{transaction_id}/reverse", response_model=ReversalResponse)
def reverse_transaction(
    transaction_id: uuid.UUID,
    payload: ReversalRequest,
    request: Request,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: IdempotencyKey,
) -> ReversalResponse:
    result = service.reverse_with_idempotency(
        db,
        user_id=user.id,
        transaction_id=transaction_id,
        reason=payload.reason,
        idempotency_key=idempotency_key,
        ip_address=client_ip(request),
    )
    if result.replayed:
        response.headers["Idempotent-Replay"] = "true"
    original = service.get_transaction(
        db, user_id=user.id, transaction_id=result.original_id
    )
    reversal = service.get_transaction(
        db, user_id=user.id, transaction_id=result.reversal_id
    )
    return ReversalResponse(
        original=detail_response(db, original),
        reversal=detail_response(db, reversal),
    )

@router.patch("/{transaction_id}", response_model=TransactionDetailResponse)
def update_transaction(
    transaction_id: uuid.UUID,
    payload: TransactionUpdate,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> TransactionDetailResponse:
    transaction = service.update_transaction_details(
        db,
        user_id=user.id,
        transaction_id=transaction_id,
        changes=payload.model_dump(exclude_unset=True),
        ip_address=client_ip(request),
    )
    return detail_response(db, transaction)