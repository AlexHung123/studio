from fastapi.testclient import TestClient

from studio.app import create_app
from studio.db import new_item_id


def test_health_has_no_auth():
    client = TestClient(create_app())
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["service"] == "studio"


def test_items_without_user_id_401():
    client = TestClient(create_app())
    res = client.get("/v1/studio/items")
    assert res.status_code == 401
    assert res.json() == {
        "error": "unauthorized",
        "message": "X-User-Id is required",
    }


def test_items_blank_user_id_401():
    client = TestClient(create_app())
    res = client.get("/v1/studio/items", headers={"X-User-Id": "   "})
    assert res.status_code == 401
    assert res.json() == {
        "error": "unauthorized",
        "message": "X-User-Id is required",
    }


def test_items_with_user_id_is_not_401():
    client = TestClient(create_app())
    res = client.get("/v1/studio/items", headers={"X-User-Id": "1"})
    assert res.status_code != 401


def test_new_item_id_is_16_lowercase_hex():
    item_id = new_item_id()
    assert len(item_id) == 16
    assert item_id == item_id.lower()
    int(item_id, 16)
    assert new_item_id() != item_id
