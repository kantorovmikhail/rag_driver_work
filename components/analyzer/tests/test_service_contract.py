from fastapi.testclient import TestClient
from uuid import UUID

from app.database import authorized_test_schema
from app.main import app


def test_analysis_defaults_and_validation_routes():
    with TestClient(app) as client:
        defaults = client.get("/api/v1/analysis/defaults")
        assert defaults.status_code == 200
        assert defaults.json()["analysis_configuration"]["timezone"] == "Asia/Almaty"

        valid = client.post("/api/v1/analysis/validate", json={})
        assert valid.status_code == 200
        assert valid.json()["valid"] is True

        invalid = client.post(
            "/api/v1/analysis/validate",
            json={"analysis_configuration": {"timezone": "Not/AZone"}},
        )
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "VALIDATION_FAILED"


def test_liveness_does_not_depend_on_database_or_core():
    with TestClient(app) as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "LIVE"


def test_readiness_reports_missing_database_password(monkeypatch):
    from app import main

    class HealthyCore:
        def health(self):
            return True

    monkeypatch.setattr(main.settings, "analyzer_db_password", None)
    monkeypatch.setattr(main, "_core", lambda: HealthyCore())
    with TestClient(main.app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["dependencies"]["database_error"] == "ANALYZER_DB_PASSWORD_NOT_CONFIGURED"


def test_schema_name_must_match_core_authorized_test_id():
    test_id = "11111111-1111-4111-8111-111111111111"
    assert authorized_test_schema(
        test_id,
        {"schema_name": "test_11111111111141118111111111111111"},
    ) == "test_11111111111141118111111111111111"
    try:
        authorized_test_schema(test_id, {"schema_name": "test_from_client"})
    except ValueError as error:
        assert "inconsistent" in str(error)
    else:
        raise AssertionError("A client-controlled schema name was accepted.")


def test_scheduling_failure_finishes_registered_run(monkeypatch):
    from app import main

    test_id = "11111111-1111-4111-8111-111111111111"
    job = {
        "id": "22222222-2222-4222-8222-222222222222",
        "worker_id": "33333333-3333-4333-8333-333333333333",
        "lease_token": "44444444-4444-4444-8444-444444444444",
    }

    class FakeCore:
        def __init__(self):
            self.finished = []

        def get_test(self, requested_test_id):
            assert requested_test_id == test_id
            return {
                "status": "READY",
                "schema_name": "test_11111111111141118111111111111111",
                "dataset_revision": 1,
            }

        def create_job(self, requested_test_id, configuration):
            return job

        def register_run(self, requested_test_id, created_job, run_id, configuration):
            assert created_job is job

        def finish(self, requested_test_id, created_job, run_id, status, details):
            self.finished.append((requested_test_id, created_job, status, details))

        def request(self, *args, **kwargs):
            raise AssertionError("A registered run must use the Analyzer finish endpoint.")

    class FailedExecutor:
        def submit(self, *args, **kwargs):
            raise RuntimeError("worker process could not be started")

        def shutdown(self, **kwargs):
            return None

    core = FakeCore()
    monkeypatch.setattr(main, "_core", lambda: core)
    monkeypatch.setattr(main, "executor", FailedExecutor())
    monkeypatch.setattr(main, "active_jobs", set())

    with TestClient(main.app) as client:
        response = client.post(
            f"/api/v1/tests/{test_id}/analysis-runs",
            json={"analysis_configuration": {}, "geographic_enrichment": {"enabled": False}},
        )

    assert response.status_code == 503
    assert len(core.finished) == 1
    assert core.finished[0][2] == "FAILED"
    assert core.finished[0][3]["code"] == "WORKER_SCHEDULING_FAILED"


def test_run_without_published_corpus_reports_corpus_validity_as_unknown(monkeypatch):
    from app import main

    class FakeCore:
        def get_job(self, job_id):
            return {"id": job_id, "result": {"stage": "INPUT_LOADING"}}

    monkeypatch.setattr(main, "_core", lambda: FakeCore())
    monkeypatch.setattr(main.database, "get_run_corpora", lambda *args: [])
    monkeypatch.setattr(
        main, "_freshness",
        lambda *args: {
            "base_result_valid": True,
            "base_result_stale_reasons": [],
            "current_dataset_revision": 1,
            "current_driver_identity_snapshot_checksum": "f" * 64,
        },
    )
    run = {
        "analysis_run_id": "55555555-5555-4555-8555-555555555555",
        "job_id": "66666666-6666-4666-8666-666666666666",
        "dataset_revision": 1,
    }

    result = main._decorate_run(
        UUID("11111111-1111-4111-8111-111111111111"), run
    )

    assert result["corpus_valid"] is None
    assert result["corpus_stale_reasons"] == []


def test_worker_jsonable_converts_nested_uuids():
    from app.worker import _jsonable

    identifier = UUID("77777777-7777-4777-8777-777777777777")
    assert _jsonable({"driver_id": identifier}) == {"driver_id": str(identifier)}


def test_completed_run_template_renders_paginated_items():
    from app.main import templates

    identifier = "11111111-1111-4111-8111-111111111111"
    html = templates.get_template("run.html").render(
        run={
            "analysis_run_id": "22222222-2222-4222-8222-222222222222",
            "job_id": "33333333-3333-4333-8333-333333333333",
            "status": "COMPLETED",
            "progress_stage": "PUBLICATION",
            "dataset_revision": 1,
            "analyzer_version": "test",
            "analysis_configuration_hash": "a" * 64,
            "result_checksum": "b" * 64,
            "base_result_valid": True,
            "base_result_stale_reasons": [],
            "error_details": None,
            "provider_warnings": [],
            "result_statistics": {
                "dataset": {
                    "successfully_analyzed_driver_count": 1,
                    "total_raw_observations": 1,
                    "detected_events_by_type": {"STOP": 1},
                },
                "trip_count": 0,
                "document_count": 0,
                "estimated_token_count": 0,
                "geographic": {"enabled": False},
            },
        },
        corpora=[],
        events={"items": [], "total": 0},
        trips={"items": [], "total": 0},
        summaries={"items": [], "total": 0},
        documents={"items": [], "total": 0},
        test_id=identifier,
        core_public_url="http://core",
        generator_public_url="http://generator",
        analyzer_public_url="http://analyzer",
    )

    assert "Persisted events" in html
    assert f"http://core/ui/tests/{identifier}/jobs" in html
