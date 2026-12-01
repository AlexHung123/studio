from fastapi.testclient import TestClient
from studio.app import create_app

def test_health_ok():
    client = TestClient(create_app())
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["service"] == "studio"
    assert body["queue"] == {"llm": 0, "media": 0}
    assert body["llm_busy"] is False
    assert body["media_busy"] is False
