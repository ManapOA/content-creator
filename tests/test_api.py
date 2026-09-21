from fastapi.testclient import TestClient

from content_creator.api import app


def test_dashboard_and_diagnostics() -> None:
    client = TestClient(app)
    page = client.get("/")
    assert page.status_code == 200
    assert "AI Content Studio" in page.text
    diagnostics = client.get("/diagnostics").json()
    assert diagnostics["mode"] == "mock"
    assert diagnostics["ready"] is True


def test_missing_run_is_404() -> None:
    response = TestClient(app).get("/runs/not-found")
    assert response.status_code == 404
