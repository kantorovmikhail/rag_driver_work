from datetime import datetime, timezone
from uuid import uuid4

from components.shared.driver_identity import assign_synthetic_names, format_driver_code
from app.main import simulation_validation_error, templates
from simulation.models import (
    DriverSimulationResult,
    SimulationResult,
    ValidationIssue,
    ValidationResult,
)


def test_generator_templates_compile():
    dashboard = templates.get_template("dashboard.html").render(
        core_ready=True,
        postgres_ready=True,
        routing_ready=True,
        jobs=[],
        tests=[],
        routes=[],
        selected_test_id=None,
    )
    templates.get_template("job_fragment.html")
    assert "Generate seed" in dashboard
    assert "Driver profile assignment" in dashboard
    assert "Random profile per driver (seeded)" in dashboard
    assert "profile_probability_calm" in dashboard
    assert "profile_probability_moderate" in dashboard
    assert "profile_probability_aggressive" in dashboard
    assert "Custom driving profile parameters" in dashboard


def test_simulation_validation_error_contains_actionable_context():
    job_id = str(uuid4())
    test_id = str(uuid4())
    snapshot_id = str(uuid4())
    driver_id = uuid4()
    started_at = datetime(2026, 1, 5, tzinfo=timezone.utc)
    issue = ValidationIssue(
        code="DAILY_DRIVING_LIMIT",
        message="Driving exceeded the daily limit",
        severity="ERROR",
        driver_id=driver_id,
        violated_rule="DAILY_DRIVING",
        started_at=started_at,
        actual_duration_seconds=39354,
        allowed_duration_seconds=36000,
    )
    driver = DriverSimulationResult(
        driver_id=driver_id,
        profile="MODERATE",
        start_at=started_at,
        end_at=started_at,
        completed=True,
        observations=(),
        ground_truth_events=(),
        statistics={
            "driver_id": driver_id,
            "route_distance_meters": 0,
            "elapsed_seconds": 0,
            "total_driving_seconds": 0,
        },
        validation=ValidationResult(valid=True),
    )
    result = SimulationResult(
        simulation_version="1.0.0",
        route_snapshot_checksum="a" * 64,
        configuration_reference={},
        seed=20260105,
        start_at=started_at,
        end_at=started_at,
        completion_status="COMPLETED",
        drivers=(driver,),
        aggregate_statistics={},
        validation=ValidationResult(valid=False, issues=(issue,)),
    )

    error = simulation_validation_error(
        job_id,
        test_id,
        "request-123",
        snapshot_id,
        result,
    )

    assert error["code"] == "SIMULATION_VALIDATION_FAILED"
    assert error["request_id"] == "request-123"
    assert error["details"]["stage"] == "GPS_SIMULATION"
    assert error["details"]["job_id"] == job_id
    assert error["details"]["test_environment_id"] == test_id
    assert error["details"]["route_snapshot_id"] == snapshot_id
    assert error["details"]["route_snapshot_checksum"] == "a" * 64
    assert error["details"]["synthetic_driver_id"] == str(driver_id)
    expected_name = " ".join(assign_synthetic_names([driver_id])[driver_id])
    assert error["details"]["driver_display_name"] == expected_name
    assert error["details"]["driving_profile"] == "MODERATE"
    assert error["details"]["validation_rule"] == "DAILY_DRIVING"
    assert error["details"]["actual_value"] == 39354
    assert error["details"]["expected_or_allowed_value"] == 36000
    assert error["details"]["simulation_timestamp"] == started_at.isoformat()
    rendered_error = templates.get_template("job_fragment.html").render(
        job={
            "id": job_id,
            "status": "FAILED",
            "progress": 85,
            "result": {"stage": "GPS_SIMULATION"},
            "heartbeat_at": None,
            "error_details": error,
        },
        test={"id": test_id, "name": "Regression test"},
    )
    assert "SIMULATION_VALIDATION_FAILED" in rendered_error
    assert expected_name in rendered_error
    assert "39354" in rendered_error
    assert "request-123" in rendered_error


def test_synthetic_driver_identity_is_deterministic_unicode_and_unique_per_batch():
    driver_ids = [uuid4() for _ in range(8)]
    first = assign_synthetic_names(driver_ids)
    second = assign_synthetic_names(list(reversed(driver_ids)))

    assert first == second
    assert len(set(first.values())) == len(driver_ids)
    assert all(any(ord(char) > 127 for char in given_name + family_name)
               for given_name, family_name in first.values())
    assert format_driver_code(1) == "DR-001"
    assert format_driver_code(1000) == "DR-1000"


def test_completed_job_fragment_shows_per_driver_statistics():
    rendered = templates.get_template("job_fragment.html").render(
        job={
            "id": str(uuid4()),
            "status": "COMPLETED",
            "progress": 100,
            "result": {
                "dataset_revision": 1,
                "generated_driver_count": 1,
                "gps_observation_count": 50,
                "ground_truth_event_count": 6,
                "historical_start_at": "2026-01-05T00:00:00+05:00",
                "historical_end_at": "2026-01-05T08:00:00+05:00",
                "driver_statistics": [{
                    "driver_id": str(uuid4()),
                    "profile": "MODERATE",
                    "completed": True,
                    "observation_count": 50,
                    "elapsed_seconds": 28800,
                }],
            },
            "heartbeat_at": None,
            "error_details": None,
        },
        test={"id": str(uuid4()), "name": "Rendered result test"},
    )

    assert "Per-driver results" in rendered
    assert "Moderate" in rendered
    assert "28800" in rendered
