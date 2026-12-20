"""Services CRUD routes with pagination, safe search, and ownership isolation.

Non-admin users can only access services they own. Requests for another user's
service return 404 (not 403) so resource IDs are not leaked. Admins bypass
ownership filtering for management tasks.
"""

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.errors import APIError
from app.models import Service, User, UserRole
from app.schemas import Page, ServiceCreate, ServiceResponse, ServiceUpdate

router = APIRouter(prefix="/services", tags=["services"])


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _get_accessible_service(db: Session, service_id: int, user: User) -> Service:
    stmt = select(Service).where(Service.id == service_id)
    if user.role != UserRole.admin:
        stmt = stmt.where(Service.owner_id == user.id)
    service = db.scalar(stmt)
    if service is None:
        raise APIError(
            status.HTTP_404_NOT_FOUND,
            "service_not_found",
            "Service not found",
        )
    return service


@router.post("", response_model=ServiceResponse, status_code=status.HTTP_201_CREATED)
def create_service(
    payload: ServiceCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Service:
    service = Service(
        name=payload.name.strip(),
        description=payload.description.strip(),
        price_cents=payload.price_cents,
        owner_id=current_user.id,
    )
    db.add(service)
    db.commit()
    db.refresh(service)
    return service


@router.get("", response_model=Page[ServiceResponse])
def list_services(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[ServiceResponse]:
    filters = []
    if current_user.role != UserRole.admin:
        filters.append(Service.owner_id == current_user.id)

    if search and search.strip():
        pattern = f"%{_escape_like(search.strip())}%"
        filters.append(
            or_(
                Service.name.ilike(pattern, escape="\\"),
                Service.description.ilike(pattern, escape="\\"),
            )
        )

    total = db.scalar(select(func.count()).select_from(Service).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Service)
            .where(*filters)
            .order_by(Service.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return Page[ServiceResponse](items=items, total=total, limit=limit, offset=offset)


@router.get("/{service_id}", response_model=ServiceResponse)
def get_service(
    service_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Service:
    return _get_accessible_service(db, service_id, current_user)


@router.patch("/{service_id}", response_model=ServiceResponse)
def update_service(
    service_id: int,
    payload: ServiceUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Service:
    service = _get_accessible_service(db, service_id, current_user)
    if payload.name is not None:
        service.name = payload.name.strip()
    if payload.description is not None:
        service.description = payload.description.strip()
    if payload.price_cents is not None:
        service.price_cents = payload.price_cents
    db.commit()
    db.refresh(service)
    return service


@router.delete("/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_service(
    service_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    service = _get_accessible_service(db, service_id, current_user)
    db.delete(service)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise APIError(
            status.HTTP_409_CONFLICT,
            "service_has_orders",
            "Service cannot be deleted because it has existing orders",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
