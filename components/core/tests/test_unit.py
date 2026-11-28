import json
import uuid
import pytest

from app.errors import ApiError
from app.lifecycle import (
    schema_name,
    validate_test_transition,
    validate_job_transition,
    validate_dataset_revision,
)
from app.services import publication_job_result, register_embedding_run, serialize_row
from app.dataset_audit import _ground_truth_schema_path
from jsonschema import Draft202012Validator, FormatChecker


def test_schema_name_is_uuid_derived():
    test_id = uuid.UUID("12345678-1234-5678-1234-567812345678")
    assert schema_name(test_id) == "test_12345678123456781234567812345678"


def test_invalid_schema_name_is_rejected():
    with pytest.raises(ValueError):
        schema_name("not-a-uuid")


def test_valid_test_transitions():
    validate_test_transition("CREATING", "EMPTY")
    validate_test_transition("READY", "DELETING")
    with pytest.raises(ValueError):
        validate_test_transition("DELETING", "READY")


def test_valid_job_transitions():
    validate_job_transition("PENDING", "RUNNING")
    validate_job_transition("RUNNING", "CANCELLED")
    with pytest.raises(ValueError):
        validate_job_transition("COMPLETED", "RUNNING")


def test_dataset_revision_rules():
    validate_dataset_revision(0, 1)
    with pytest.raises(ValueError):
        validate_dataset_revision(1, 1)


def test_publication_job_result_keeps_summary_without_dataset_payload():
    publication = {
        "users": [{"id": "driver-1"}],
        "observations": [{"driver_id": "driver-1"}],
        "ground_truth": [],
        "job_summary": {"driver_statistics": [{"driver_id": "driver-1", "completed": True}]},
    }

    result = publication_job_result(publication, 3, "REPLACE")

    assert result == {
        "driver_statistics": [{"driver_id": "driver-1", "completed": True}],
        "dataset_revision": 3,
        "mode": "REPLACE",
        "generated_driver_count": 1,
        "gps_observation_count": 1,
        "ground_truth_event_count": 0,
    }
    assert "publication" not in result


def test_publication_job_result_rejects_invalid_summary():
    with pytest.raises(ApiError, match="job_summary"):
        publication_job_result({"job_summary": []}, 1, "REPLACE")


def embedding_configuration():
    return {
        "provider_id": "openai",
        "model_id": "text-embedding-3-small",
        "requested_dimensions": 1536,
        "batch_size": 64,
        "max_batch_tokens": 24000,
        "max_document_tokens": 8191,
        "max_documents": 1000,
        "request_timeout_seconds": 30,
        "retry_count": 2,
        "distance_metric": "cosine",
        "input_construction_policy": "content-only",
        "input_construction_version": "1.0.0",
        "api_base_url": "https://api.openai.com/v1",
    }


def test_embedding_registration_rejects_credentials_in_configuration():
    configuration = embedding_configuration()
    configuration["api_key"] = "not-a-real-secret"
    with pytest.raises(ApiError, match="unsupported fields") as error:
        register_embedding_run(
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
            "00000000-0000-4000-8000-000000000003",
            "00000000-0000-4000-8000-000000000004",
            "00000000-0000-4000-8000-000000000005",
            "00000000-0000-4000-8000-000000000006",
            configuration,
        )
    assert error.value.status_code == 422
    assert "not-a-real-secret" not in str(error.value)


def test_embedding_registration_rejects_non_https_provider_endpoint():
    configuration = embedding_configuration()
    configuration["api_base_url"] = "http://api.example.test/v1"
    with pytest.raises(ApiError, match="must use HTTPS") as error:
        register_embedding_run(
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
            "00000000-0000-4000-8000-000000000003",
            "00000000-0000-4000-8000-000000000004",
            "00000000-0000-4000-8000-000000000005",
            "00000000-0000-4000-8000-000000000006",
            configuration,
        )
    assert error.value.status_code == 422


def test_embedding_registration_rejects_malformed_provider_endpoint():
    configuration = embedding_configuration()
    configuration["api_base_url"] = "https://[invalid"
    with pytest.raises(ApiError, match="not a valid HTTPS URL") as error:
        register_embedding_run(
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
            "00000000-0000-4000-8000-000000000003",
            "00000000-0000-4000-8000-000000000004",
            "00000000-0000-4000-8000-000000000005",
            "00000000-0000-4000-8000-000000000006",
            configuration,
        )
    assert error.value.status_code == 422


def test_persisted_ground_truth_audit_uses_contract_schema():
    schema = _ground_truth_schema_path()
    validator = Draft202012Validator(
        json.loads(schema.read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )
    event = {
        "id": "00000000-0000-4000-8000-000000000001",
        "generation_run_id": "00000000-0000-4000-8000-000000000002",
        "dataset_revision": 1,
        "driver_id": "00000000-0000-4000-8000-000000000003",
        "event_type": "DRIVING",
        "started_at": "2026-01-05T00:00:00+00:00",
        "ended_at": "2026-01-05T01:00:00+00:00",
        "attributes": {},
    }

    assert validator.is_valid(event)
    assert not validator.is_valid(
        {key: value for key, value in event.items() if key != "event_type"}
    )
