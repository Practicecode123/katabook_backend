"""Comprehensive end-to-end pytest suite for KataBook Pro API."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def auth_headers(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/auth/login",
        json={"email": "admin@khatabook.local", "password": "Admin@123"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "bearer"
    assert "access_token" in body and body["access_token"]
    assert body["user"]["role"] == "admin"
    return {"Authorization": f"Bearer {body['access_token']}"}


def test_health_check(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "ok"
    assert data["db"] == "connected"


def test_unauthenticated_requests_rejected_with_401(client: TestClient):
    for path in (
        "/api/auth/me",
        "/api/dashboard",
        "/api/clients",
        "/api/dues/all",
        "/api/payments",
        "/api/reports",
        "/api/users",
        "/api/audit-logs",
    ):
        r = client.get(path)
        assert r.status_code == 401, f"{path} returned {r.status_code}: {r.text}"


def test_login_wrong_credentials_rejected_uniformly(client: TestClient):
    r_bad_pw = client.post(
        "/api/auth/login",
        json={"email": "admin@khatabook.local", "password": "WrongPassword!"},
    )
    r_bad_email = client.post(
        "/api/auth/login",
        json={"email": "nobody@khatabook.local", "password": "WrongPassword!"},
    )
    assert r_bad_pw.status_code == 401
    assert r_bad_email.status_code == 401
    assert r_bad_pw.json()["detail"] == r_bad_email.json()["detail"]


def test_auth_me_with_bearer(client: TestClient, auth_headers: dict[str, str]):
    r = client.get("/api/auth/me", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == "admin@khatabook.local"


def test_invalid_id_returns_400(client: TestClient, auth_headers: dict[str, str]):
    r = client.get("/api/clients/not-a-valid-id", headers=auth_headers)
    assert r.status_code == 400, r.text


def test_client_missing_phone_returns_422(client: TestClient, auth_headers: dict[str, str]):
    r = client.post(
        "/api/clients",
        headers=auth_headers,
        json={"name": "Missing Phone Client"},
    )
    assert r.status_code == 422, r.text


def test_cors_preflight_allows_authorization_header(client: TestClient):
    r = client.options(
        "/api/clients",
        headers={
            "Origin": "https://sunildue.vercel.app",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert r.status_code == 200, r.text
    assert r.headers.get("access-control-allow-origin") == "https://sunildue.vercel.app"
    allow_headers = (r.headers.get("access-control-allow-headers") or "").lower()
    assert "authorization" in allow_headers or "*" in allow_headers


def test_full_crud_and_cascade_delete(client: TestClient, auth_headers: dict[str, str]):
    # 1. Create client
    r = client.post(
        "/api/clients",
        headers=auth_headers,
        json={
            "name": "Pytest Client",
            "phone": "9876501234",
            "address": "Hyderabad",
            "notes": "VIP",
            "allow_duplicate_phone": True,
        },
    )
    assert r.status_code == 201, r.text
    client_id = r.json()["id"]

    # 2. List clients includes new client
    r = client.get("/api/clients", headers=auth_headers)
    assert r.status_code == 200
    assert any(c["id"] == client_id for c in r.json())

    # 3. Get one client
    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["client"]["name"] == "Pytest Client"

    # 4. Update client
    r = client.put(
        f"/api/clients/{client_id}",
        headers=auth_headers,
        json={"name": "Pytest Client Updated", "address": "Bengaluru"},
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Pytest Client Updated"

    # 5. Create due via nested /api/clients/{id}/dues
    r = client.post(
        f"/api/clients/{client_id}/dues",
        headers=auth_headers,
        json={
            "purpose": "Consulting",
            "due_amount": 10000.00,
            "due_date": "2026-12-25",
            "due_time": "10:30:00",
        },
    )
    assert r.status_code == 201, r.text
    due_id = r.json()["id"]

    # 6. List dues via nested & global routes
    r = client.get(f"/api/clients/{client_id}/dues", headers=auth_headers)
    assert r.status_code == 200
    assert any(d["id"] == due_id for d in r.json())

    # 7. Update due
    r = client.put(
        f"/api/clients/{client_id}/dues/{due_id}",
        headers=auth_headers,
        json={"purpose": "Consulting Updated", "due_amount": 12000.00},
    )
    assert r.status_code == 200
    assert float(r.json()["due_amount"]) == 12000.00

    # 8. Create payment -> outstanding recalculates (12000 - 4000 = 8000)
    r = client.post(
        f"/api/clients/{client_id}/payments",
        headers=auth_headers,
        json={
            "due_id": due_id,
            "amount": 4000.00,
            "payment_date": "2026-12-19",
            "payment_time": "11:00:00",
            "note": "Part 1",
        },
    )
    assert r.status_code == 201, r.text
    payment_id = r.json()["id"]

    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert float(r.json()["client"]["outstanding"]) == 8000.00

    # 9. Overpayment rejected
    r = client.post(
        "/api/payments",
        headers=auth_headers,
        json={
            "due_id": due_id,
            "amount": 9000.00,
            "payment_date": "2026-12-19",
            "payment_time": "11:05:00",
        },
    )
    assert r.status_code == 400

    # 10. Update payment -> outstanding recalculates (12000 - 5000 = 7000)
    r = client.put(
        f"/api/clients/{client_id}/payments/{payment_id}",
        headers=auth_headers,
        json={"amount": 5000.00},
    )
    assert r.status_code == 200
    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert float(r.json()["client"]["outstanding"]) == 7000.00

    # 11. Delete payment -> outstanding recalculates (12000)
    r = client.delete(
        f"/api/clients/{client_id}/payments/{payment_id}", headers=auth_headers
    )
    assert r.status_code == 200
    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert float(r.json()["client"]["outstanding"]) == 12000.00

    # 12. Clear all dues -> outstanding becomes 0
    r = client.post(f"/api/clients/{client_id}/clear", headers=auth_headers)
    assert r.status_code == 200
    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert float(r.json()["client"]["outstanding"]) == 0.00

    # 13. Delete due directly
    r = client.post(
        "/api/dues",
        headers=auth_headers,
        json={
            "client_id": client_id,
            "purpose": "Temp Due",
            "due_amount": 500.00,
            "due_date": "2026-12-26",
            "due_time": "09:00:00",
        },
    )
    assert r.status_code == 201
    temp_due_id = r.json()["id"]
    r = client.delete(f"/api/dues/{temp_due_id}", headers=auth_headers)
    assert r.status_code == 200

    # 14. Delete client -> cascades to remaining dues & payments
    r = client.delete(f"/api/clients/{client_id}", headers=auth_headers)
    assert r.status_code == 200

    r = client.get(f"/api/clients/{client_id}", headers=auth_headers)
    assert r.status_code == 404

    all_dues = client.get("/api/dues/all", headers=auth_headers).json()
    assert not any(d["client_id"] == client_id for d in all_dues)
    all_payments = client.get("/api/payments", headers=auth_headers).json()
    assert not any(p["client_id"] == client_id for p in all_payments)


def test_six_rapid_bad_logins_rate_limited_429(client: TestClient):
    statuses = []
    for _ in range(6):
        r = client.post(
            "/api/auth/login",
            json={"email": "nobody@khatabook.local", "password": "BadPassword!"},
        )
        statuses.append(r.status_code)
    assert 429 in statuses, f"Expected 429 in {statuses}"
