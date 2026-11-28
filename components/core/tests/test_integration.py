import os
import uuid

import pytest
from sqlalchemy import text

from app.database import engine
from app.lifecycle import initialize, schema_name
from app.services import create_test, delete_test, create_job, heartbeat_job, finish_job


pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL to run PostgreSQL integration tests",
)


@pytest.fixture
def ready_db():
    result = initialize()
    assert result["ready"] is True
    return engine


def test_create_isolated_and_delete(ready_db):
    test_a = create_test("integration-a-" + uuid.uuid4().hex[:8], "A")
    test_b = create_test("integration-b-" + uuid.uuid4().hex[:8], "B")
    assert test_a["schema_name"] != test_b["schema_name"]
    assert test_a["dataset_revision"] == 0
    with ready_db.connect() as conn:
        a = conn.execute(text(
            "SELECT 1 FROM information_schema.tables WHERE table_schema=:schema AND table_name='location_history'"
        ), {"schema": test_a["schema_name"]}).scalar()
        b = conn.execute(text(
            "SELECT 1 FROM information_schema.tables WHERE table_schema=:schema AND table_name='location_history'"
        ), {"schema": test_b["schema_name"]}).scalar()
    assert a == 1 and b == 1
    delete_test(test_a["id"], True)
    with ready_db.connect() as conn:
        remaining = conn.execute(text(
            "SELECT 1 FROM pg_namespace WHERE nspname=:schema"
        ), {"schema": test_b["schema_name"]}).scalar()
    assert remaining == 1
    delete_test(test_b["id"], True)


def test_concurrent_job_registration_and_heartbeat(ready_db):
    test = create_test("integration-job-" + uuid.uuid4().hex[:8], "Job")
    job = create_job(test["id"], "generator", "generate", {"seed": 1})
    worker_id = job["worker_id"]
    lease_token = job["lease_token"]
    heartbeat = heartbeat_job(job["id"], worker_id, lease_token)
    assert "lease_expires_at" in heartbeat
    with pytest.raises(Exception):
        create_job(test["id"], "generator", "generate_again", {})
    completed = finish_job(job["id"], worker_id, lease_token, "COMPLETED", {"ok": True})
    assert completed["status"] == "COMPLETED"
    delete_test(test["id"], True)


def test_generator_runtime_has_minimal_visualization_access(ready_db):
    test = create_test("integration-permissions-" + uuid.uuid4().hex[:8], "Permissions")
    name = test["schema_name"]
    for role in ("analyzer", "rag"):
        with ready_db.begin() as conn:
            conn.execute(text(f'SET LOCAL ROLE "{role}"'))
            conn.execute(text(f'SELECT count(*) FROM "{name}".location_history')).scalar_one()
        for forbidden_table in ("ground_truth_events", "generation_runs", "route_snapshots"):
            with pytest.raises(Exception):
                with ready_db.begin() as conn:
                    conn.execute(text(f'SET LOCAL ROLE "{role}"'))
                    conn.execute(text(
                        f'SELECT * FROM "{name}"."{forbidden_table}" LIMIT 1'
                    )).first()

    with ready_db.connect() as conn:
        is_superuser = conn.execute(text("""
            SELECT rolsuper FROM pg_roles WHERE rolname='generator_runtime'
        """)).scalar_one()
    assert is_superuser is False
    with ready_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE generator_runtime"))
        conn.execute(text("SELECT 1")).scalar_one()
        assert conn.execute(text(
            f"SELECT has_schema_privilege('generator_runtime', '{name}', 'USAGE')"
        )).scalar_one() is True
        conn.execute(text(f'SELECT count(*) FROM "{name}".location_history')).scalar_one()
    for forbidden_query in (
        f'SELECT * FROM "{name}".users LIMIT 1',
        f'SELECT * FROM "{name}".generation_runs LIMIT 1',
        f'SELECT * FROM "{name}".ground_truth_events LIMIT 1',
        f'SELECT * FROM "{name}".route_snapshots LIMIT 1',
        "SELECT * FROM core.jobs LIMIT 1",
        "UPDATE core.jobs SET status='FAILED' WHERE false",
        "UPDATE core.test_locks SET expires_at=now() WHERE false",
        'CREATE SCHEMA unauthorized_runtime_schema',
    ):
        with pytest.raises(Exception):
            with ready_db.begin() as conn:
                conn.execute(text("SET LOCAL ROLE generator_runtime"))
                conn.execute(text(forbidden_query))

    with ready_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE generator_runtime"))
        assert conn.execute(text(
            "SELECT has_schema_privilege('generator_runtime', 'core', 'USAGE')"
        )).scalar_one() is False

    with ready_db.begin() as conn:
        conn.execute(text("SET LOCAL ROLE evaluation"))
        conn.execute(text(f'SELECT count(*) FROM "{name}".ground_truth_events')).scalar_one()
        conn.execute(text(f'SELECT count(*) FROM "{name}".users')).scalar_one()
    delete_test(test["id"], True)
