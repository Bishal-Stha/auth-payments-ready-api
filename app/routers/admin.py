"""Admin-only routes protected by RBAC."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_db, require_admin
from app.models import Order, User
from app.schemas import OrderResponse, Page, UserResponse

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/users", response_model=Page[UserResponse])
def list_all_users(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> Page[UserResponse]:
    total = db.scalar(select(func.count()).select_from(User)) or 0
    items = list(
        db.scalars(select(User).order_by(User.id.asc()).limit(limit).offset(offset)).all()
    )
    return Page[UserResponse](items=items, total=total, limit=limit, offset=offset)


@router.get("/orders", response_model=Page[OrderResponse])
def list_all_orders(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> Page[OrderResponse]:
    total = db.scalar(select(func.count()).select_from(Order)) or 0
    items = list(
        db.scalars(select(Order).order_by(Order.id.asc()).limit(limit).offset(offset)).all()
    )
    return Page[OrderResponse](items=items, total=total, limit=limit, offset=offset)
