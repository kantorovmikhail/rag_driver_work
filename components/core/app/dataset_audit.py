import argparse
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import text

from .database import engine


SCHEMA_NAME_RE = re.compile(r"^test_[0-9a-f]{32}$")
EXPECTED_COLUMNS = {
    "users": {
        "id", "first_name", "last_name", "display_name", "driver_code",
    },
    "driver_identity_code_sequence": {"singleton", "next_value"},
    "location_history": {"driver_id", "recorded_at", "latitude", "longitude"},
    "generation_runs": {
        "id", "dataset_revision", "mode", "seed", "generator_version",
        "configuration_version", "configuration", "route_snapshot_ids",
        "status", "started_at", "finished_at",
    },
    "ground_truth_events": {
        "id", "generation_run_id", "dataset_revision", "driver_id",
        "event_type", "started_at", "ended_at", "attributes",
    },
    "route_snapshots": {
        "id", "provider", "provider_request", "provider_response_hash",
        "geometry_geojson", "road_attributes", "created_at",
    },
}


def _ground_truth_schema_path() -> Path:
    adjacent = Path(__file__).with_name("ground-truth-event.schema.json")
    if adjacent.exists():
        return adjacent
    workspace = Path(__file__).resolve().parents[3]
    return workspace / "contracts" / "schemas" / "ground-truth-event.schema.json"


def _event_document(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "generation_run_id": str(row["generation_run_id"]),
        "dataset_revision": row["dataset_revision"],
        "driver_id": str(row["driver_id"]),
        "event_type": row["event_type"],
        "started_at": row["started_at"].isoformat(),
        "ended_at": row["ended_at"].isoformat() if row["ended_at"] else None,
        "attributes": row["attributes"],
    }


def audit_test_environment(test_id: str) -> dict[str, Any]:
    test_uuid = UUID(test_id)
    schema_validator = Draft202012Validator(
        json.loads(_ground_truth_schema_path().read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )

    with engine.connect() as conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        test = conn.execute(text("""
            SELECT id, status, schema_name, dataset_revision
            FROM core.test_environments
            WHERE id=:test_id
        """), {"test_id": test_uuid}).mappings().one_or_none()
        if test is None:
            raise ValueError(f"Test environment {test_id} was not found.")

        schema_name = test["schema_name"]
        if not SCHEMA_NAME_RE.fullmatch(schema_name):
            raise ValueError(f"Test environment {test_id} has an invalid schema name.")
        quoted_schema = f'"{schema_name}"'

        actual_columns: dict[str, set[str]] = {}
        column_rows = conn.execute(text("""
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema=:schema_name
        """), {"schema_name": schema_name}).all()
        for table_name, column_name in column_rows:
            actual_columns.setdefault(table_name, set()).add(column_name)
        missing_columns = {
            table_name: sorted(columns - actual_columns.get(table_name, set()))
            for table_name, columns in EXPECTED_COLUMNS.items()
            if columns - actual_columns.get(table_name, set())
        }

        raw_counts = conn.execute(text(f"""
            SELECT
                (SELECT count(*) FROM {quoted_schema}.users) AS users,
                (SELECT count(*) FROM {quoted_schema}.location_history) AS observations,
                (SELECT count(*) FROM {quoted_schema}.generation_runs) AS generation_runs,
                (SELECT count(*) FROM {quoted_schema}.ground_truth_events) AS ground_truth_events,
                (SELECT count(*) FROM {quoted_schema}.route_snapshots) AS route_snapshots,
                (SELECT min(recorded_at) FROM {quoted_schema}.location_history) AS first_recorded_at,
                (SELECT max(recorded_at) FROM {quoted_schema}.location_history) AS last_recorded_at,
                (SELECT count(*) FROM {quoted_schema}.location_history
                 WHERE latitude NOT BETWEEN -90 AND 90
                    OR longitude NOT BETWEEN -180 AND 180) AS invalid_coordinates,
                (SELECT count(*) FROM {quoted_schema}.location_history l
                 LEFT JOIN {quoted_schema}.users u ON u.id=l.driver_id
                 WHERE u.id IS NULL) AS orphan_observations,
                (SELECT count(*) FROM (
                    SELECT driver_id, recorded_at
                    FROM {quoted_schema}.location_history
                    GROUP BY driver_id, recorded_at
                    HAVING count(*) > 1
                 ) duplicate_keys) AS duplicate_observation_keys
        """)).mappings().one()

        event_rows = conn.execute(text(f"""
            SELECT id, generation_run_id, dataset_revision, driver_id, event_type,
                   started_at, ended_at, attributes
            FROM {quoted_schema}.ground_truth_events
            ORDER BY started_at, id
        """)).mappings().all()
        event_type_counts = conn.execute(text(f"""
            SELECT event_type, count(*) AS count
            FROM {quoted_schema}.ground_truth_events
            GROUP BY event_type
            ORDER BY event_type
        """)).all()
        ground_truth_errors = []
        invalid_event_durations = 0
        for row in event_rows:
            document = _event_document(row)
            errors = sorted(
                schema_validator.iter_errors(document),
                key=lambda error: list(error.absolute_path),
            )
            for error in errors[:5]:
                if len(ground_truth_errors) < 100:
                    ground_truth_errors.append({
                        "event_id": document["id"],
                        "path": list(error.absolute_path),
                        "message": error.message,
                    })
            if row["ended_at"] is not None and row["ended_at"] < row["started_at"]:
                invalid_event_durations += 1

        reference_errors = conn.execute(text(f"""
            SELECT
                (SELECT count(*) FROM {quoted_schema}.ground_truth_events e
                 LEFT JOIN {quoted_schema}.users u ON u.id=e.driver_id
                 WHERE u.id IS NULL) AS orphan_event_drivers,
                (SELECT count(*) FROM {quoted_schema}.ground_truth_events e
                 LEFT JOIN {quoted_schema}.generation_runs r ON r.id=e.generation_run_id
                 WHERE r.id IS NULL OR e.dataset_revision != r.dataset_revision
                    OR e.dataset_revision > :active_revision) AS invalid_event_references,
                (SELECT count(*) FROM {quoted_schema}.generation_runs r
                 WHERE r.dataset_revision > :active_revision) AS future_generation_runs
        """), {"active_revision": test["dataset_revision"]}).mappings().one()

        runs = conn.execute(text(f"""
            SELECT id, route_snapshot_ids, configuration
            FROM {quoted_schema}.generation_runs
            ORDER BY dataset_revision
        """)).mappings().all()
        snapshots = conn.execute(text(f"""
            SELECT id, provider_response_hash
            FROM {quoted_schema}.route_snapshots
        """)).all()
        snapshot_checksums = {
            str(snapshot_id): checksum.strip()
            for snapshot_id, checksum in snapshots
        }
        route_checksum_errors = []
        for run in runs:
            configuration = run["configuration"]
            expected_checksum = configuration.get("route_snapshot_checksum", "")
            run_snapshot_ids = [str(snapshot_id) for snapshot_id in run["route_snapshot_ids"]]
            if not run_snapshot_ids or any(
                snapshot_id not in snapshot_checksums
                or snapshot_checksums[snapshot_id] != expected_checksum
                for snapshot_id in run_snapshot_ids
            ):
                if len(route_checksum_errors) < 100:
                    route_checksum_errors.append(str(run["id"]))

        raw_valid = (
            not missing_columns
            and raw_counts["invalid_coordinates"] == 0
            and raw_counts["orphan_observations"] == 0
            and raw_counts["duplicate_observation_keys"] == 0
        )
        ground_truth_valid = (
            not ground_truth_errors
            and invalid_event_durations == 0
            and reference_errors["orphan_event_drivers"] == 0
            and reference_errors["invalid_event_references"] == 0
            and reference_errors["future_generation_runs"] == 0
            and not route_checksum_errors
        )

        return {
            "test_id": str(test["id"]),
            "status": test["status"],
            "dataset_revision": test["dataset_revision"],
            "read_only": True,
            "raw_data_report": {
                "counts": {
                    "users": raw_counts["users"],
                    "observations": raw_counts["observations"],
                    "generation_runs": raw_counts["generation_runs"],
                    "ground_truth_events": raw_counts["ground_truth_events"],
                    "route_snapshots": raw_counts["route_snapshots"],
                },
                "observation_time_range": {
                    "first": raw_counts["first_recorded_at"].isoformat()
                    if raw_counts["first_recorded_at"] else None,
                    "last": raw_counts["last_recorded_at"].isoformat()
                    if raw_counts["last_recorded_at"] else None,
                },
                "missing_required_columns": missing_columns,
                "invalid_coordinates": raw_counts["invalid_coordinates"],
                "orphan_observations": raw_counts["orphan_observations"],
                "duplicate_observation_keys": raw_counts["duplicate_observation_keys"],
                "valid": raw_valid,
            },
            "privileged_ground_truth_report": {
                "event_type_counts": {
                    event_type: count for event_type, count in event_type_counts
                },
                "schema_errors": ground_truth_errors,
                "invalid_event_durations": invalid_event_durations,
                "orphan_event_drivers": reference_errors["orphan_event_drivers"],
                "invalid_event_references": reference_errors["invalid_event_references"],
                "future_generation_runs": reference_errors["future_generation_runs"],
                "route_checksum_errors": route_checksum_errors,
                "valid": ground_truth_valid,
                "rest_policy_replay": "not_performed",
            },
            "overall_valid": raw_valid and ground_truth_valid,
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only audit for persisted GPS datasets and privileged ground truth."
    )
    parser.add_argument(
        "--test-id",
        action="append",
        required=True,
        help="Test environment UUID; may be supplied more than once.",
    )
    args = parser.parse_args()
    reports = [audit_test_environment(test_id) for test_id in args.test_id]
    print(json.dumps(reports, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
