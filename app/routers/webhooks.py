"""Signed payment webhook endpoint (payments-ready, NO live provider).

Verifies HMAC-SHA256 signatures from X-Webhook-Signature using constant-time
comparison and records event_id in webhook_events for replay-safe idempotency.
No live payment processor is connected and no real money is moved.
"""

import hashlib
import hmac

from fastapi import APIRouter, Depends, Header, Request, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.deps import get_db
from app.errors import APIError
from app.models import Order, OrderStatus, WebhookEvent
from app.schemas import WebhookAckResponse, WebhookPayload

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

_EVENT_STATUS_MAP = {
    "payment.succeeded": OrderStatus.paid,
    "payment.failed": OrderStatus.failed,
    "payment.cancelled": OrderStatus.cancelled,
}


def compute_webhook_signature(raw_body: bytes, secret: str) -> str:
    """Compute hex-encoded HMAC-SHA256 signature for a webhook payload."""
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    if not signature_header:
        return False
    provided = signature_header.strip()
    if provided.startswith("sha256="):
        provided = provided[7:]
    expected = compute_webhook_signature(raw_body, get_settings().webhook_secret)
    return hmac.compare_digest(expected, provided)


@router.post("/payments", response_model=WebhookAckResponse)
async def payments_webhook(
    request: Request,
    x_webhook_signature: str | None = Header(default=None, alias="X-Webhook-Signature"),
    db: Session = Depends(get_db),
) -> WebhookAckResponse:
    raw_body = await request.body()
    if not _verify_signature(raw_body, x_webhook_signature):
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_webhook_signature",
            "Webhook signature verification failed",
        )

    try:
        payload = WebhookPayload.model_validate_json(raw_body)
    except ValidationError as exc:
        raise APIError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "validation_error",
            "Invalid webhook payload",
        ) from exc

    existing_event = db.scalar(
        select(WebhookEvent).where(WebhookEvent.event_id == payload.event_id)
    )
    if existing_event is not None:
        return WebhookAckResponse(status="duplicate_ignored", event_id=payload.event_id)

    target_status = _EVENT_STATUS_MAP.get(payload.event_type)
    if target_status is None:
        db.add(WebhookEvent(event_id=payload.event_id, event_type=payload.event_type))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return WebhookAckResponse(status="duplicate_ignored", event_id=payload.event_id)
        return WebhookAckResponse(status="ignored", event_id=payload.event_id)

    order = db.get(Order, payload.order_id)
    if order is None:
        raise APIError(
            status.HTTP_404_NOT_FOUND,
            "order_not_found",
            "Order referenced by webhook was not found",
        )

    ack_status = "processed"
    if order.status == OrderStatus.pending:
        order.status = target_status
    else:
        ack_status = "already_finalized"

    db.add(WebhookEvent(event_id=payload.event_id, event_type=payload.event_type))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return WebhookAckResponse(status="duplicate_ignored", event_id=payload.event_id)

    db.refresh(order)
    return WebhookAckResponse(
        status=ack_status,
        event_id=payload.event_id,
        order_id=order.id,
        order_status=order.status,
    )
