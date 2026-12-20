"""Tests for services CRUD, pagination, search safety, ownership isolation, and RBAC."""

from app.models import UserRole


def _create_service(client, headers, name="Window Cleaning", description="Exterior glass", price_cents=5000):
    resp = client.post(
        "/services",
        headers=headers,
        json={"name": name, "description": description, "price_cents": price_cents},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_services_crud_lifecycle(client, create_user, login_tokens, auth_headers):
    create_user("owner@example.com")
    headers = auth_headers(login_tokens("owner@example.com")["access_token"])

    svc = _create_service(client, headers)
    svc_id = svc["id"]

    fetched = client.get(f"/services/{svc_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Window Cleaning"

    updated = client.patch(
        f"/services/{svc_id}",
        headers=headers,
        json={"name": "Premium Window Cleaning", "price_cents": 7500},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Premium Window Cleaning"
    assert updated.json()["price_cents"] == 7500

    deleted = client.delete(f"/services/{svc_id}", headers=headers)
    assert deleted.status_code == 204

    missing = client.get(f"/services/{svc_id}", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "service_not_found"


def test_service_ownership_isolation_returns_404(client, create_user, login_tokens, auth_headers):
    create_user("a@example.com")
    create_user("b@example.com")
    headers_a = auth_headers(login_tokens("a@example.com")["access_token"])
    headers_b = auth_headers(login_tokens("b@example.com")["access_token"])

    svc_b = _create_service(client, headers_b, name="B Private Service")
    svc_b_id = svc_b["id"]

    # User A sees none of User B's services in list or direct lookup/mutation.
    listing = client.get("/services", headers=headers_a)
    assert listing.status_code == 200
    assert listing.json()["total"] == 0

    assert client.get(f"/services/{svc_b_id}", headers=headers_a).status_code == 404
    assert (
        client.patch(f"/services/{svc_b_id}", headers=headers_a, json={"name": "Hacked"}).status_code
        == 404
    )
    assert client.delete(f"/services/{svc_b_id}", headers=headers_a).status_code == 404


def test_services_pagination_and_search(client, create_user, login_tokens, auth_headers):
    create_user("pager@example.com")
    headers = auth_headers(login_tokens("pager@example.com")["access_token"])

    for idx in range(5):
        _create_service(client, headers, name=f"Cleaning Tier {idx}", description="Home care", price_cents=1000 * (idx + 1))
    _create_service(client, headers, name="Bicycle Repair", description="Brake and gear tuning", price_cents=3500)

    page1 = client.get("/services?limit=2&offset=0", headers=headers).json()
    assert page1["total"] == 6
    assert page1["limit"] == 2
    assert page1["offset"] == 0
    assert len(page1["items"]) == 2

    page3 = client.get("/services?limit=2&offset=4", headers=headers).json()
    assert len(page3["items"]) == 2

    found_name = client.get("/services?search=bicycle", headers=headers).json()
    assert found_name["total"] == 1
    assert found_name["items"][0]["name"] == "Bicycle Repair"

    found_desc = client.get("/services?search=tuning", headers=headers).json()
    assert found_desc["total"] == 1


def test_search_sql_injection_and_wildcard_safety(client, create_user, login_tokens, auth_headers):
    create_user("sqli@example.com")
    headers = auth_headers(login_tokens("sqli@example.com")["access_token"])
    _create_service(client, headers, name="100% Organic Lawn Care", description="No chemicals")
    _create_service(client, headers, name="Standard Plumbing", description="Pipe repair")

    # Classic SQL injection payload must be treated as plain text.
    sqli = client.get("/services", params={"search": "' OR 1=1 --"}, headers=headers)
    assert sqli.status_code == 200
    assert sqli.json()["total"] == 0

    # Literal '%' wildcard must match only the service containing '%'.
    wildcard = client.get("/services", params={"search": "%"}, headers=headers)
    assert wildcard.status_code == 200
    assert wildcard.json()["total"] == 1
    assert wildcard.json()["items"][0]["name"] == "100% Organic Lawn Care"


def test_delete_service_with_orders_returns_409(client, create_user, login_tokens, auth_headers):
    create_user("seller@example.com")
    headers = auth_headers(login_tokens("seller@example.com")["access_token"])
    svc = _create_service(client, headers)

    order = client.post(
        "/orders",
        headers={**headers, "Idempotency-Key": "svc-lock-key-1"},
        json={"service_id": svc["id"]},
    )
    assert order.status_code == 201

    resp = client.delete(f"/services/{svc['id']}", headers=headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "service_has_orders"


def test_rbac_user_blocked_and_admin_allowed(client, create_user, login_tokens, auth_headers):
    create_user("normal@example.com", role=UserRole.user)
    create_user("admin@example.com", role=UserRole.admin)

    user_headers = auth_headers(login_tokens("normal@example.com")["access_token"])
    admin_headers = auth_headers(login_tokens("admin@example.com")["access_token"])

    svc = _create_service(client, user_headers, name="User Owned Service")

    # Regular user blocked from admin routes.
    assert client.get("/admin/users", headers=user_headers).status_code == 403
    assert client.get("/admin/orders", headers=user_headers).status_code == 403

    # Admin allowed on admin routes and can manage another user's service.
    admin_users = client.get("/admin/users", headers=admin_headers)
    assert admin_users.status_code == 200
    assert admin_users.json()["total"] == 2

    admin_orders = client.get("/admin/orders", headers=admin_headers)
    assert admin_orders.status_code == 200

    assert client.get(f"/services/{svc['id']}", headers=admin_headers).status_code == 200
    assert (
        client.patch(f"/services/{svc['id']}", headers=admin_headers, json={"price_cents": 9999}).status_code
        == 200
    )
    assert client.delete(f"/services/{svc['id']}", headers=admin_headers).status_code == 204
