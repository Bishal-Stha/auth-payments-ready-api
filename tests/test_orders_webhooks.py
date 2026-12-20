"""Tests for idempotent orders, ownership isolation, and HMAC-signed webhooks."""

import json

from sqlalchemy import func, select

from app.config import get_settings
from app.models import Order, UserRole
from app.routers.webhooks import compute_webhook_signature


def _setup_service(client, headers, price_cents=4200):
    resp = client.post(
        "/services",
        headers=headers,
        json={"name": "Boiler Check", "description": "Safety check", "price_cents": price_cents},
    )
    assert resp.status_code == 201
    return resp.json()


def _signed_post(client, payload: dict, prefix: str = ""):
    raw = json.dumps(payload).encode("utf-8")
    sig = compute_webhook_signature(raw, get_settings().webhook_secret)
    return client.post(
        "/webhooks/payments",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": f"{prefix}{sig}",
        },
    )


def test_order_creation_uses_server_price_and_idempotency(
    client, create_user, login_tokens, auth_headers, session_factory
):
    create_user("shop@example.com")
    create_user("buyer@example.com")
    shop_headers = auth_headers(login_tokens("shop@example.com")["access_token"])
    buyer_headers = auth_headers(login_tokens("buyer@example.com")["access_token"])

    svc = _setup_service(client, shop_headers, price_cents=6500)

    first = client.post(
        "/orders",
        headers={**buyer_headers, "Idempotency-Key": "order-key-001"},
        json={"service_id": svc["id"]},
    )
    assert first.status_code == 201
    order = first.json()
    assert order["amount_cents"] == 6500
    assert order["status"] == "pending"

    replay = client.post(
        "/orders",
        headers={**buyer_headers, "Idempotency-Key": "order-key-001"},
        json={"service_id": svc["id"]},
    )
    assert replay.status_code == 200
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert replay.json()["id"] == order["id"]

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_order_missing_or_conflicting_idempotency_key(client, create_user, login_tokens, auth_headers):
    create_user("u1@example.com")
    create_user("u2@example.com")
    h1 = auth_headers(login_tokens("u1@example.com")["access_token"])
    h2 = auth_headers(login_tokens("u2@example.com")["access_token"])
    svc = _setup_service(client, h1)

    missing = client.post("/orders", headers=h1, json={"service_id": svc["id"]})
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "missing_idempotency_key"

    blank = client.post("/orders", headers={**h1, "Idempotency-Key": "   "}, json={"service_id": svc["id"]})
    assert blank.status_code == 400

    assert (
        client.post("/orders", headers={**h1, "Idempotency-Key": "shared-key"}, json={"service_id": svc["id"]}).status_code
        == 201
    )
    conflict = client.post(
        "/orders",
        headers={**h2, "Idempotency-Key": "shared-key"},
        json={"service_id": svc["id"]},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_key_conflict"


def test_order_for_missing_service_returns_404(client, create_user, login_tokens, auth_headers):
    create_user("miss@example.com")
    headers = auth_headers(login_tokens("miss@example.com")["access_token"])
    resp = client.post("/orders", headers={**headers, "Idempotency-Key": "k-404"}, json={"service_id": 9999})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "service_not_found"


def test_order_ownership_isolation_and_admin_visibility(client, create_user, login_tokens, auth_headers):
    create_user("alice@example.com")
    create_user("bob@example.com")
    create_user("boss@example.com", role=UserRole.admin)

    ha = auth_headers(login_tokens("alice@example.com")["access_token"])
    hb = auth_headers(login_tokens("bob@example.com")["access_token"])
    hadmin = auth_headers(login_tokens("boss@example.com")["access_token"])

    svc = _setup_service(client, ha)
    order_a = client.post("/orders", headers={**ha, "Idempotency-Key": "ka"}, json={"service_id": svc["id"]}).json()
    client.post("/orders", headers={**hb, "Idempotency-Key": "kb"}, json={"service_id": svc["id"]})

    # Bob cannot read Alice's order (404) and sees only his own in list.
    assert client.get(f"/orders/{order_a['id']}", headers=hb).status_code == 404
    assert client.get("/orders", headers=hb).json()["total"] == 1

    # Admin sees both orders and can read Alice's order.
    assert client.get("/orders", headers=hadmin).json()["total"] == 2
    assert client.get(f"/orders/{order_a['id']}", headers=hadmin).status_code == 200


def test_webhook_valid_signature_updates_order_and_replays_ignored(
    client, create_user, login_tokens, auth_headers
):
    create_user("w@example.com")
    headers = auth_headers(login_tokens("w@example.com")["access_token"])
    svc = _setup_service(client, headers)
    order = client.post("/orders", headers={**headers, "Idempotency-Key": "wh-1"}, json={"service_id": svc["id"]}).json()

    event = {"event_id": "evt_001", "event_type": "payment.succeeded", "order_id": order["id"]}
    resp = _signed_post(client, event)
    assert resp.status_code == 200
    assert resp.json()["status"] == "processed"
    assert resp.json()["order_status"] == "paid"

    # Verify order status persisted.
    assert client.get(f"/orders/{order['id']}", headers=headers).json()["status"] == "paid"

    # Duplicate replay must be ignored safely.
    dup = _signed_post(client, event)
    assert dup.status_code == 200
    assert dup.json()["status"] == "duplicate_ignored"

    # A different event attempting to flip a finalized order preserves paid status.
    late_fail = _signed_post(
        client, {"event_id": "evt_002", "event_type": "payment.failed", "order_id": order["id"]}
    )
    assert late_fail.status_code == 200
    assert late_fail.json()["status"] == "already_finalized"
    assert late_fail.json()["order_status"] == "paid"


def test_webhook_sha256_prefix_and_failed_event(client, create_user, login_tokens, auth_headers):
    create_user("wf@example.com")
    headers = auth_headers(login_tokens("wf@example.com")["access_token"])
    svc = _setup_service(client, headers)
    order = client.post("/orders", headers={**headers, "Idempotency-Key": "wh-2"}, json={"service_id": svc["id"]}).json()

    resp = _signed_post(
        client,
        {"event_id": "evt_fail_1", "event_type": "payment.failed", "order_id": order["id"]},
        prefix="sha256=",
    )
    assert resp.status_code == 200
    assert resp.json()["order_status"] == "failed"


def test_webhook_invalid_or_missing_signature_rejected(client):
    raw = json.dumps({"event_id": "evt_bad", "event_type": "payment.succeeded", "order_id": 1}).encode("utf-8")

    missing = client.post("/webhooks/payments", content=raw, headers={"Content-Type": "application/json"})
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "invalid_webhook_signature"

    bad = client.post(
        "/webhooks/payments",
        content=raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": "deadbeef"},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_webhook_signature"


def test_webhook_unknown_event_missing_order_and_bad_json(client):
    unknown = _signed_post(client, {"event_id": "evt_unk", "event_type": "charge.note", "order_id": 1})
    assert unknown.status_code == 200
    assert unknown.json()["status"] == "ignored"

    missing_order = _signed_post(
        client, {"event_id": "evt_no_order", "event_type": "payment.succeeded", "order_id": 9999}
    )
    assert missing_order.status_code == 404
    assert missing_order.json()["error"]["code"] == "order_not_found"

    bad_raw = b"{not-valid-json"
    sig = compute_webhook_signature(bad_raw, get_settings().webhook_secret)
    malformed = client.post(
        "/webhooks/payments",
        content=bad_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"
