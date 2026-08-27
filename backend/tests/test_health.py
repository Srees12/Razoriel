from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_reports_status_and_modes():
    response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["payment_mode"] in {"RAZORPAY_TEST", "LOCAL_SIMULATION"}
    assert body["database"] in {"connected", "unavailable"}


def test_payment_mode_defaults_to_local_simulation_without_razorpay_keys():
    from app.core.config import Settings

    settings = Settings(razorpay_key_id="", razorpay_key_secret="")

    assert settings.payment_mode == "LOCAL_SIMULATION"
    assert settings.razorpay_configured is False
