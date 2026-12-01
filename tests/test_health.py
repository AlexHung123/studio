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


def test_health_counts_queued_jobs(client):
    body = {
        "type": "infographic",
        "chatId": "chat-1",
        "pins": [{"library": "private", "path": "notes"}],
    }
    assert client.post("/v1/studio/jobs", headers={"X-User-Id": "1"}, json=body).status_code == 202
    assert client.post("/v1/studio/jobs", headers={"X-User-Id": "1"}, json=body).status_code == 202
    res = client.get("/health")
    assert res.status_code == 200
    payload = res.json()
    assert payload["ok"] is True
    assert payload["service"] == "studio"
    assert payload["queue"]["llm"] == 2
    assert payload["queue"]["media"] == 0
    assert payload["llm_busy"] is False
    assert payload["media_busy"] is False
