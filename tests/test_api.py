"""End-to-end verification suite for KhataBook Pro backend APIs."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from app.main import app


def run_tests() -> None:
    with TestClient(app) as client:
        # 1. Health check
        r = client.get("/api/health")
        assert r.status_code == 200, r.text

        # 2. Unauthorized check
        r = client.get("/api/clients")
        assert r.status_code == 401, r.text

        # 3. Login as admin
        r = client.post(
            "/api/auth/login",
            json={"email": "admin@khatabook.local", "password": "Admin@123"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["role"] == "admin"

        # 4. Create client
        r = client.post(
            "/api/clients",
            json={"name": "Test Client", "phone": "9998887776", "address": "Mumbai"},
        )
        assert r.status_code == 201, r.text
        c_data = r.json()
        client_id = c_data["id"]

        # 5. Create due
        r = client.post(
            "/api/dues",
            json={
                "client_id": client_id,
                "purpose": "Website Design",
                "due_amount": 10000.00,
                "due_date": "2026-12-19",
                "due_time": "10:30:00",
            },
        )
        assert r.status_code == 201, r.text
        due_id = r.json()["id"]

        # 6. Partial payment
        r = client.post(
            "/api/payments",
            json={
                "due_id": due_id,
                "amount": 4000.00,
                "payment_date": "2026-12-19",
                "payment_time": "11:00:00",
                "note": "Advance",
            },
        )
        assert r.status_code == 201, r.text

        # 7. Overpayment rejected
        r = client.post(
            "/api/payments",
            json={
                "due_id": due_id,
                "amount": 7000.00,
                "payment_date": "2026-12-19",
                "payment_time": "11:05:00",
            },
        )
        assert r.status_code == 400, r.text

        # 8. Verify client totals
        r = client.get(f"/api/clients/{client_id}")
        assert r.status_code == 200, r.text
        profile = r.json()
        assert float(profile["client"]["outstanding"]) == 6000.00

        # 9. Clear all dues
        r = client.post(f"/api/clients/{client_id}/clear")
        assert r.status_code == 200, r.text
        r = client.get(f"/api/clients/{client_id}")
        assert float(r.json()["client"]["outstanding"]) == 0.00

        # 10. Clean up test client
        r = client.delete(f"/api/clients/{client_id}")
        assert r.status_code == 200, r.text

    print("ALL API TESTS PASSED")


if __name__ == "__main__":
    run_tests()
