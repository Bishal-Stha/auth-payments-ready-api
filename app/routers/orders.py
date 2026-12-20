"""Orders routes with Idempotency-Key deduplication and ownership isolation.

Payments-ready design only: no live payment provider is connected and no real
money is charged. Order amounts are always copied server-side from the service.
"""

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.errors import APIError
from app.models import Order, OrderStatus, Service, User, UserRole
from app.schemas import OrderCreate, OrderResponse, Page

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Order:
    if idempotency_key is None or not idempotency_key.strip():
        raise APIError(
            status.HTTP_400_BAD_REQUEST,
            "missing_idempotency_key",
            "Idempotency-Key header is required",
        )
    key = idempotency_key.strip()
    if len(key) > 128:
        raise APIError(
            status.HTTP_400_BAD_REQUEST,
            "invalid_idempotency_key",
            "Idempotency-Key must be 128 characters or fewer",
        )

    existing = db.scalar(select(Order).where(Order.idempotency_key == key))
    if existing is not None:
        if existing.user_id != current_user.id and current_user.role != UserRole.admin:
            raise APIError(
                status.HTTP_409_CONFLICT,
                "idempotency_key_conflict",
                "Idempotency-Key is already in use",
            )
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
        return existing

    service = db.get(Service, payload.service_id)
    if service is None:
        raise APIError(
            status.HTTP_404_NOT_FOUND,
            "service_not_found",
            "Service not found",
        )

    order = Order(
        user_id=current_user.id,
        service_id=service.id,
        amount_cents=service.price_cents,
        status=OrderStatus.pending,
        idempotency_key=key,
    )
    db.add(order)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.scalar(select(Order).where(Order.idempotency_key == key))
        if existing is not None and (
            existing.user_id == current_user.id or current_user.role == UserRole.admin
        ):
            response.status_code = status.HTTP_200_OK
            response.headers["Idempotent-Replayed"] = "true"
            return existing
        raise APIError(
            status.HTTP_409_CONFLICT,
            "idempotency_key_conflict",
            "Idempotency-Key is already in use",
        ) from exc

    db.refresh(order)
    return order


@router.get("", response_model=Page[OrderResponse])
def list_orders(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[OrderResponse]:
    filters = []
    if current_user.role != UserRole.admin:
        filters.append(Order.user_id == current_user.id)

    total = db.scalar(select(func.count()).select_from(Order).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Order)
            .where(*filters)
            .order_by(Order.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return Page[OrderResponse](items=items, total=total, limit=limit, offset=offset)


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Order:
    stmt = select(Order).where(Order.id == order_id)
    if current_user.role != UserRole.admin:
        stmt = stmt.where(Order.user_id == current_user.id)
    order = db.scalar(stmt)
    if order is None:
        raise APIError(
            status.HTTP_404_NOT_FOUND,
            "order_not_found",
            "Order not found",
        )
    return order
