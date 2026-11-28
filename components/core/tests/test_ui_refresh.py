import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import engine
from app.main import app
from app.services import delete_test


pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL to run HTTP UI integration tests",
)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def owned_ids():
    ids = []
    yield ids
    for test_id in reversed(ids):
        delete_test(test_id, True)


def create_api_test(client, owned_ids, name=None):
    name = name or f"ui-test-{uuid.uuid4().hex}"
    response = client.post("/api/v1/tests", json={"name": name})
    assert response.status_code == 202, response.text
    test_id = response.json()["id"]
    owned_ids.append(test_id)
    return response.json()


def test_htmx_create_emits_database_backed_table_and_count(client, owned_ids):
    name = f"ui-create-{uuid.uuid4().hex}"
    before = client.get("/api/v1/tests", params={"limit": 1}).json()["total"]
    response = client.post(
        "/ui/tests",
        data={"name": name, "description": "created by HTMX regression", "page_size": "10"},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    test = client.get("/api/v1/tests", params={"limit": 100}).json()
    created = next(item for item in test["items"] if item["name"] == name)
    owned_ids.append(created["id"])
    assert response.headers["HX-Trigger"] == "testsChanged"
    assert 'id="notification"' in response.text and "notification-success" in response.text
    assert 'id="test-table-section"' in response.text
    assert name in response.text
    assert f">{before + 1}</strong>" in response.text
    assert '<option value="10" selected>' in response.text
    assert "Showing 1–10 of" in response.text


def test_create_from_second_page_returns_first_page(client, owned_ids):
    for index in range(11):
        create_api_test(client, owned_ids, f"ui-page-{uuid.uuid4().hex}-{index}")
    second_page = client.get("/ui/tests/table", params={"page": 2, "page_size": 10})
    assert second_page.status_code == 200
    assert "Showing 11–20 of" in second_page.text

    name = f"ui-new-first-{uuid.uuid4().hex}"
    response = client.post(
        "/ui/tests",
        data={"name": name, "description": "", "page_size": "10"},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    created = next(item for item in client.get("/api/v1/tests", params={"limit": 100}).json()["items"] if item["name"] == name)
    owned_ids.append(created["id"])
    assert name in response.text
    assert "Showing 1–10 of" in response.text
    assert '<option value="10" selected>' in response.text


def test_delete_updates_table_count_and_clamps_last_page(client, owned_ids):
    target = create_api_test(client, owned_ids, f"ui-last-row-{uuid.uuid4().hex}")
    target_id = target["id"]
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE core.test_environments SET created_at=:created_at WHERE id=:id"),
            {"created_at": datetime(1, 1, 1, tzinfo=timezone.utc), "id": target_id},
        )

    total = client.get("/api/v1/tests", params={"limit": 1}).json()["total"]
    padding = (1 - total % 10) % 10
    if total < 11:
        padding += 10
    for index in range(padding):
        filler = create_api_test(client, owned_ids, f"ui-last-filler-{uuid.uuid4().hex}-{index}")
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE core.test_environments SET created_at=:created_at WHERE id=:id"),
                {
                    "created_at": datetime(1, 1, 2 + index, tzinfo=timezone.utc),
                    "id": filler["id"],
                },
            )

    before = client.get("/api/v1/tests", params={"limit": 1}).json()["total"]
    pages = (before + 9) // 10
    page_response = client.get("/ui/tests/table", params={"page": pages, "page_size": 10})
    assert target_id in page_response.text
    response = client.post(
        f"/ui/tests/{target_id}/delete",
        data={"page": pages, "page_size": 10},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    owned_ids.remove(target_id)
    after = client.get("/api/v1/tests", params={"limit": 1}).json()["total"]
    assert after == before - 1
    assert "notification-success" in response.text
    assert target_id not in response.text
    assert f"Showing {(pages - 2) * 10 + 1}–{after} of {after}" in response.text
    assert f">{after}</strong>" in response.text
    assert '<option value="10" selected>' in response.text


def test_failed_create_and_locked_delete_keep_database_state(client, owned_ids):
    test = create_api_test(client, owned_ids)
    duplicate = client.post(
        "/ui/tests",
        data={"name": test["name"], "description": "keep value", "page_size": "10"},
        headers={"HX-Request": "true"},
    )
    assert duplicate.status_code == 409
    assert "notification-error" in duplicate.text
    assert "test-table-section" not in duplicate.text
    assert test["id"] in [item["id"] for item in client.get("/api/v1/tests", params={"limit": 100}).json()["items"]]

    job = client.post(
        "/api/v1/jobs",
        json={"test_id": test["id"], "component": "generator", "job_type": "ui-lock", "configuration": {}},
    ).json()
    rejected = client.post(
        f"/ui/tests/{test['id']}/delete",
        data={"page": 1, "page_size": 10},
        headers={"HX-Request": "true"},
    )
    assert rejected.status_code == 409
    assert "notification-error" in rejected.text
    assert "test-table-section" not in rejected.text
    assert client.get(f"/api/v1/tests/{test['id']}").status_code == 200
    completed = client.post(
        f"/api/v1/jobs/{job['id']}/complete",
        json={"worker_id": job["worker_id"], "lease_token": job["lease_token"]},
    )
    assert completed.status_code == 200


def test_details_navigation_delete_redirect_and_repeated_operations(client, owned_ids):
    for _ in range(3):
        test = create_api_test(client, owned_ids)
        details = client.get(f"/tests/{test['id']}")
        assert details.status_code == 200
        assert test["name"] in details.text
        assert "No active jobs." in details.text
        assert "hx-trigger=\"every 10s\"" in details.text

        deleted = client.post(
            f"/ui/tests/{test['id']}/delete",
            data={"redirect": "true", "page": 1, "page_size": 10},
            headers={"HX-Request": "true"},
        )
        assert deleted.status_code == 200
        assert deleted.headers["HX-Redirect"] == "/?notice=deleted"
        owned_ids.remove(test["id"])
        landing = client.get(deleted.headers["HX-Redirect"])
        assert landing.status_code == 200
        assert "Test environment deleted." in landing.text
