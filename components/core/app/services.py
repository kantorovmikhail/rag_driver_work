import hashlib
import json
import math
import uuid
import re
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from sqlalchemy import bindparam, text

from .config import settings
from .database import engine
from .errors import ApiError
from .lifecycle import (
    allocate_driver_codes,
    utcnow,
    schema_name,
    migrate_test_schema,
    revoke_component_ground_truth,
    recover_stale_jobs,
)


ACTIVE_STATUSES = ("PENDING", "RUNNING", "CANCELLING")
COMPONENTS = ("core", "generator", "analyzer", "rag", "evaluation")


def serialize_row(row):
    data = dict(row._mapping)
    for key, value in list(data.items()):
        if hasattr(value, "isoformat"):
            data[key] = value.isoformat()
        elif isinstance(value, Decimal):
            data[key] = float(value)
        elif isinstance(value, uuid.UUID):
            data[key] = str(value)
    return data


def validate_uuid(value):
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ApiError(422, "VALIDATION_FAILED", "A valid UUID is required.")


def create_test(name, description):
    name = name.strip()
    if not name:
        raise ApiError(422, "VALIDATION_FAILED", "Test name must not be blank.")
    test_id = uuid.uuid4()
    name_schema = schema_name(test_id)
    now = utcnow()
    with engine.begin() as conn:
        existing = conn.execute(text("SELECT id FROM core.test_environments WHERE name=:name"), {"name": name}).first()
        if existing:
            raise ApiError(409, "STATE_CONFLICT", "A test environment with this name already exists.")
        conn.execute(text("""
            INSERT INTO core.test_environments
            (id,name,description,schema_name,status,dataset_revision,created_at,updated_at)
            VALUES (:id,:name,:description,:schema_name,'CREATING',0,:now,:now)
        """), {"id": test_id, "name": name, "description": description, "schema_name": name_schema, "now": now})
    try:
        with engine.begin() as conn:
            migrate_test_schema(conn, test_id)
            revoke_component_ground_truth(conn, test_id)
            conn.execute(text("""
                UPDATE core.test_environments SET status='EMPTY', updated_at=:now WHERE id=:id
            """), {"id": test_id, "now": utcnow()})
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE core.test_environments SET status='FAILED', updated_at=:now WHERE id=:id
            """), {"id": test_id, "now": utcnow()})
            conn.execute(text("DROP SCHEMA IF EXISTS " + '"' + name_schema + '" CASCADE'))
        raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test environment creation failed.", {"reason": str(exc)})
    return get_test(test_id)


def list_tests(status=None, limit=20, cursor=None, page=1, page_size=None):
    limit = max(1, min(int(page_size or limit), 100))
    page = max(1, int(page))
    offset = (page - 1) * limit
    params = {"limit": limit, "offset": offset}
    where = ""
    if status:
        where = "WHERE status=:status"
        params["status"] = status
    rows = []
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT id,name,description,schema_name,status,dataset_revision,created_at,updated_at
            FROM core.test_environments
            """ + where + """
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
        """), params)
        rows = [serialize_row(row) for row in result]
        count_row = conn.execute(text(
            "SELECT COUNT(*) FROM core.test_environments " + where
        ), params if status else {}).scalar_one()
    total = count_row
    return {
        "items": rows,
        "next_cursor": None,
        "total": total,
        "page": page,
        "page_size": limit,
        "pages": max(1, (total + limit - 1) // limit),
    }


def publication_job_result(publication, revision, mode):
    summary = publication.get("job_summary", {})
    if not isinstance(summary, dict):
        raise ApiError(422, "VALIDATION_FAILED", "Publication job_summary must be an object.")
    return {
        **summary,
        "dataset_revision": revision,
        "mode": mode,
        "generated_driver_count": len(publication.get("users", [])),
        "gps_observation_count": len(publication.get("observations", [])),
        "ground_truth_event_count": len(publication.get("ground_truth", [])),
    }


def get_test(test_id):
    test_id = validate_uuid(test_id)
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT id,name,description,schema_name,status,dataset_revision,created_at,updated_at
            FROM core.test_environments WHERE id=:id
        """), {"id": test_id}).first()
    if not row:
        raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
    return serialize_row(row)


def get_test_statistics(test_id):
    test_id = validate_uuid(test_id)
    test = get_test(test_id)
    name = test["schema_name"]
    with engine.connect() as conn:
        users = conn.execute(text(f'Select count(*) from "{name}".users')).scalar_one()
        observations = conn.execute(text(f'Select count(*) from "{name}".location_history')).scalar_one()
        ground_truth = conn.execute(text(f'Select count(*) from "{name}".ground_truth_events')).scalar_one()
        generation_runs = conn.execute(text(f'Select count(*) from "{name}".generation_runs')).scalar_one()
    return {
        "test_id": str(test_id),
        "dataset_revision": test["dataset_revision"],
        "counts": {
            "users": users,
            "observations": observations,
            "ground_truth_events": ground_truth,
            "generation_runs": generation_runs,
        },
        "creation_date": test["created_at"],
        "status": test["status"],
    }


def _gps_dataset_snapshot(conn, test_id, expected_revision=None):
    test_id = validate_uuid(test_id)
    test = conn.execute(text("""
        SELECT id, schema_name, dataset_revision
        FROM core.test_environments
        WHERE id=:id
    """), {"id": test_id}).first()
    if not test:
        raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
    expected_schema = schema_name(test_id)
    if test.schema_name != expected_schema:
        raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test schema metadata is inconsistent.")
    if expected_revision is not None and test.dataset_revision != expected_revision:
        raise ApiError(
            409,
            "STATE_CONFLICT",
            "The active dataset changed; refresh the GPS track selection.",
            {"current_dataset_revision": test.dataset_revision},
        )
    return test, expected_schema


def get_gps_drivers(test_id):
    with engine.connect().execution_options(
        isolation_level="REPEATABLE READ"
    ) as conn, conn.begin():
        test, name = _gps_dataset_snapshot(conn, test_id)
        rows = conn.execute(text(f"""
            SELECT u.id, u.first_name, u.last_name, u.display_name, u.driver_code,
                   COUNT(l.driver_id) AS observation_count,
                   MIN(l.recorded_at) AS first_recorded_at,
                   MAX(l.recorded_at) AS last_recorded_at
            FROM "{name}".users AS u
            LEFT JOIN "{name}".location_history AS l ON l.driver_id=u.id
            GROUP BY u.id, u.first_name, u.last_name, u.display_name, u.driver_code
            ORDER BY u.driver_code, u.id
        """))
        drivers = [serialize_row(row) for row in rows]
        range_row = conn.execute(text(f"""
            SELECT MIN(recorded_at) AS first_recorded_at,
                   MAX(recorded_at) AS last_recorded_at
            FROM "{name}".location_history
        """)).first()
        return {
            "test_id": str(test.id),
            "dataset_revision": test.dataset_revision,
            "drivers": drivers,
            "observation_range": serialize_row(range_row),
        }


def get_driver_directory(test_id):
    with engine.connect().execution_options(
        isolation_level="REPEATABLE READ"
    ) as conn, conn.begin():
        test, name = _gps_dataset_snapshot(conn, test_id)
        rows = conn.execute(text(f'''
            SELECT id AS driver_id, first_name, last_name, display_name, driver_code
            FROM "{name}".users
            ORDER BY id
        '''))
        return {
            "test_id": str(test.id),
            "dataset_revision": test.dataset_revision,
            "drivers": [serialize_row(row) for row in rows],
        }


def get_gps_tracks(
    test_id,
    driver_ids,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    expected_revision: int | None = None,
    max_points_per_driver: int = 1000,
):
    if (start_at is None) != (end_at is None):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "Both start_at and end_at are required for a custom time range.",
        )
    if start_at is not None and end_at is not None and end_at < start_at:
        raise ApiError(422, "VALIDATION_FAILED", "end_at must not precede start_at.")
    if (
        (start_at is not None and start_at.utcoffset() is None)
        or (end_at is not None and end_at.utcoffset() is None)
    ):
        raise ApiError(422, "VALIDATION_FAILED", "GPS time filters must include a timezone.")
    if not 100 <= max_points_per_driver <= 2000:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "max_points_per_driver must be between 100 and 2000.",
        )

    try:
        selected_ids = list(dict.fromkeys(validate_uuid(value) for value in driver_ids))
    except ApiError:
        raise
    if not selected_ids:
        raise ApiError(422, "VALIDATION_FAILED", "Select at least one driver.")
    if len(selected_ids) > 20:
        raise ApiError(422, "VALIDATION_FAILED", "At most 20 drivers may be selected.")

    query_template = """
        WITH filtered AS (
            SELECT driver_id, recorded_at, latitude, longitude,
                   COUNT(*) OVER (PARTITION BY driver_id) AS actual_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY driver_id ORDER BY recorded_at
                   ) AS point_number,
                   LAG(recorded_at) OVER (
                       PARTITION BY driver_id ORDER BY recorded_at
                   ) AS previous_at,
                   LEAD(recorded_at) OVER (
                       PARTITION BY driver_id ORDER BY recorded_at
                   ) AS next_at
            FROM "{schema}".location_history
            WHERE driver_id IN :driver_ids
              AND (CAST(:start_at AS TIMESTAMPTZ) IS NULL OR recorded_at >= :start_at)
              AND (CAST(:end_at AS TIMESTAMPTZ) IS NULL OR recorded_at <= :end_at)
        ),
        prioritized AS (
            SELECT *,
                   CASE
                     WHEN point_number = 1 OR point_number = actual_count THEN 0
                     WHEN (previous_at IS NOT NULL
                           AND recorded_at - previous_at > INTERVAL '5 minutes')
                       OR (next_at IS NOT NULL
                           AND next_at - recorded_at > INTERVAL '5 minutes') THEN 1
                     WHEN MOD(
                         point_number,
                         GREATEST(
                             1,
                             CEIL(actual_count::numeric / :max_points)::bigint
                         )
                     ) = 0 THEN 2
                     ELSE 3
                   END AS display_priority
            FROM filtered
        ),
        ranked AS (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY driver_id
                       ORDER BY display_priority, recorded_at
                   ) AS display_number
            FROM prioritized
        )
        SELECT driver_id, recorded_at, latitude, longitude, actual_count
        FROM ranked
        WHERE display_number <= :max_points
        ORDER BY driver_id, recorded_at
    """
    with engine.connect().execution_options(
        isolation_level="REPEATABLE READ"
    ) as conn, conn.begin():
        test, name = _gps_dataset_snapshot(conn, test_id, expected_revision)
        drivers = conn.execute(
            text(f"""
                SELECT id, first_name, last_name, display_name, driver_code
                FROM "{name}".users
                WHERE id IN :driver_ids
                ORDER BY driver_code, id
            """).bindparams(bindparam("driver_ids", expanding=True)),
            {"driver_ids": selected_ids},
        ).fetchall()
        if len(drivers) != len(selected_ids):
            raise ApiError(404, "NOT_FOUND", "One or more selected drivers were not found.")

        params = {
            "driver_ids": selected_ids,
            "start_at": start_at,
            "end_at": end_at,
            "max_points": max_points_per_driver,
        }
        rows = conn.execute(
            text(query_template.replace("{schema}", name)).bindparams(
                bindparam("driver_ids", expanding=True)
            ),
            params,
        ).fetchall()

    driver_tracks = {
        str(row.id): {
            "driver_id": str(row.id),
            "first_name": row.first_name,
            "last_name": row.last_name,
            "display_name": row.display_name,
            "driver_code": row.driver_code,
            "actual_observation_count": 0,
            "displayed_point_count": 0,
            "points": [],
        }
        for row in drivers
    }
    for row in rows:
        track = driver_tracks[str(row.driver_id)]
        track["actual_observation_count"] = row.actual_count
        track["points"].append({
            "recorded_at": row.recorded_at.isoformat(),
            "latitude": row.latitude,
            "longitude": row.longitude,
        })
    for track in driver_tracks.values():
        track["displayed_point_count"] = len(track["points"])

    return {
        "test_id": str(test.id),
        "dataset_revision": test.dataset_revision,
        "gap_threshold_seconds": 300,
        "max_points_per_driver": max_points_per_driver,
        "actual_observation_count": sum(
            track["actual_observation_count"] for track in driver_tracks.values()
        ),
        "displayed_point_count": sum(
            track["displayed_point_count"] for track in driver_tracks.values()
        ),
        "time_range": {
            "start_at": start_at.isoformat() if start_at else None,
            "end_at": end_at.isoformat() if end_at else None,
        },
        "tracks": list(driver_tracks.values()),
    }


def delete_test(test_id, confirmation):
    test_id = validate_uuid(test_id)
    if confirmation is not True:
        raise ApiError(422, "VALIDATION_FAILED", "Explicit confirmation is required.")
    now = utcnow()
    with engine.begin() as conn:
        test_row = conn.execute(text("""
            SELECT id,name,schema_name,status FROM core.test_environments
            WHERE id=:id FOR UPDATE
        """), {"id": test_id}).first()
        if not test_row:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        lock = conn.execute(text("""
            SELECT l.job_id,j.status,l.expires_at
            FROM core.test_locks l JOIN core.jobs j ON j.id=l.job_id
            WHERE l.test_id=:id AND l.expires_at > :now
        """), {"id": test_id, "now": now}).first()
        if lock:
            raise ApiError(409, "STATE_CONFLICT", "An active operation holds the test lock.")
        name = test_row.schema_name
        conn.execute(text("""
            UPDATE core.test_environments SET status='DELETING', updated_at=:now WHERE id=:id
        """), {"id": test_id, "now": now})
        conn.execute(text("DROP SCHEMA IF EXISTS " + '"' + name + '" CASCADE'))
        conn.execute(text("DELETE FROM core.test_environments WHERE id=:id"), {"id": test_id})
    return {"status": "DELETED", "timestamp": now.isoformat()}


def create_job(test_id, component, job_type, configuration):
    test_id = validate_uuid(test_id)
    if component not in COMPONENTS:
        raise ApiError(422, "VALIDATION_FAILED", "Unsupported component.")
    recover_stale_jobs()
    now = utcnow()
    job_id = uuid.uuid4()
    worker_id = uuid.uuid4()
    lease_token = uuid.uuid4()
    expires_at = now + timedelta(seconds=settings.lock_lease_seconds)
    with engine.begin() as conn:
        test_row = conn.execute(text(
            "SELECT id,status FROM core.test_environments WHERE id=:id FOR UPDATE"
        ), {"id": test_id}).first()
        if not test_row:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        existing = conn.execute(text("""
            SELECT 1 FROM core.test_locks l
            JOIN core.jobs j ON j.id=l.job_id
            WHERE l.test_id=:id AND l.expires_at > :now
              AND j.status IN ('PENDING','RUNNING','CANCELLING')
        """), {"id": test_id, "now": now}).first()
        if existing:
            raise ApiError(409, "STATE_CONFLICT", "Test already has an active mutating operation.")
        conn.execute(text("DELETE FROM core.test_locks WHERE test_id=:id"), {"id": test_id})
        conn.execute(text("""
            INSERT INTO core.jobs
            (id,test_id,component,job_type,status,progress,configuration,created_at,
             started_at,heartbeat_at,cancellation_requested,worker_id)
            VALUES (:id,:test_id,:component,:job_type,'PENDING',0,:configuration,:now,:now,:now,false,:worker_id)
        """), {
            "id": job_id, "test_id": test_id, "component": component, "job_type": job_type,
            "configuration": json.dumps(configuration), "now": now, "worker_id": worker_id,
        })
        conn.execute(text("""
            INSERT INTO core.test_locks
            (test_id,job_id,worker_id,acquired_at,expires_at,lease_token)
            VALUES (:test_id,:job_id,:worker_id,:now,:expires,:token)
        """), {
            "test_id": test_id, "job_id": job_id, "worker_id": worker_id,
            "now": now, "expires": expires_at, "token": lease_token,
        })
    job = get_job(job_id)
    job["worker_id"] = str(worker_id)
    job["lease_token"] = str(lease_token)
    job["lease_expires_at"] = expires_at.isoformat()
    return job


def get_job(job_id):
    job_id = validate_uuid(job_id)
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT id,test_id,component,job_type,status,progress,configuration,result,error_details,
                   cancellation_requested,created_at,started_at,finished_at,heartbeat_at,worker_id
            FROM core.jobs WHERE id=:id
        """), {"id": job_id}).first()
    if not row:
        raise ApiError(404, "NOT_FOUND", "Job was not found.")
    return serialize_row(row)


def list_jobs(test_id=None, status=None, limit=20, component=None, page=1, page_size=None, group=None):
    limit = max(1, min(int(page_size or limit), 100))
    page = max(1, int(page))
    offset = (page - 1) * limit
    clauses = []
    params = {"limit": limit, "offset": offset}
    if test_id:
        params["test_id"] = validate_uuid(test_id)
        clauses.append("test_id=:test_id")
    if status:
        clauses.append("status=:status")
        params["status"] = status
    if component:
        clauses.append("component=:component")
        params["component"] = component
    if group == "active":
        clauses.append("status IN ('PENDING','RUNNING','CANCELLING')")
    elif group == "history":
        clauses.append("status IN ('COMPLETED','FAILED','CANCELLED')")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT id,test_id,component,job_type,status,progress,configuration,result,error_details,
                   cancellation_requested,created_at,started_at,finished_at,heartbeat_at,worker_id
            FROM core.jobs
            """ + where + """
            ORDER BY created_at DESC LIMIT :limit OFFSET :offset
        """), params).all()
        count = conn.execute(text("SELECT COUNT(*) FROM core.jobs" + where), params).scalar_one()
    total = count
    return {
        "items": [serialize_row(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": limit,
        "pages": max(1, (total + limit - 1) // limit),
    }


def authorize_worker(job_id, worker_id, lease_token):
    job_id = validate_uuid(job_id)
    worker_id = validate_uuid(worker_id)
    lease_token = validate_uuid(lease_token)
    now = utcnow()
    with engine.begin() as conn:
        row = conn.execute(text("""
            SELECT j.status,l.worker_id,l.lease_token,l.expires_at
            FROM core.jobs j JOIN core.test_locks l ON l.job_id=j.id
            WHERE j.id=:job_id FOR UPDATE
        """), {"job_id": job_id}).first()
        if not row:
            raise ApiError(409, "STALE_WORKER", "The worker no longer owns an active lease.")
        if str(row.worker_id) != str(worker_id) or str(row.lease_token) != str(lease_token):
            raise ApiError(409, "STALE_WORKER", "Worker or lease token does not match.")
        if row.expires_at <= now:
            raise ApiError(409, "STALE_WORKER", "The job lease has expired.")
        if row.status not in ("PENDING", "RUNNING", "CANCELLING"):
            raise ApiError(409, "STATE_CONFLICT", "The job is not active.")
    return now


def start_job(job_id, worker_id, lease_token):
    now = authorize_worker(job_id, worker_id, lease_token)
    with engine.begin() as conn:
        job = conn.execute(text("""
            SELECT test_id,component FROM core.jobs WHERE id=:id FOR UPDATE
        """), {"id": job_id}).mappings().first()
        if not job:
            raise ApiError(404, "NOT_FOUND", "Job was not found.")
        conn.execute(text("""
            UPDATE core.jobs SET status='RUNNING',started_at=COALESCE(started_at,:now),
                                heartbeat_at=:now,worker_id=:worker_id
            WHERE id=:id
        """), {"now": now, "worker_id": worker_id, "id": job_id})
        if job["component"] == "analyzer" and job["test_id"] is not None:
            test_schema = schema_name(job["test_id"])
            conn.execute(text(f'''
                UPDATE "{test_schema}".analysis_runs
                SET status='RUNNING',execution_started_at=:now
                WHERE job_id=:job_id AND status='PENDING'
            '''), {"now": now, "job_id": job_id})
        if job["component"] == "rag" and job["test_id"] is not None:
            test_schema = schema_name(job["test_id"])
            conn.execute(text(f'''
                UPDATE "{test_schema}".embedding_runs
                SET status='RUNNING',started_at=COALESCE(started_at,:now)
                WHERE core_job_id=:job_id AND status='PENDING'
            '''), {"now": now, "job_id": job_id})
    return get_job(job_id)


def heartbeat_job(job_id, worker_id, lease_token):
    now = authorize_worker(job_id, worker_id, lease_token)
    expires = now + timedelta(seconds=settings.lock_lease_seconds)
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE core.test_locks SET expires_at=:expires
            WHERE job_id=:id AND worker_id=:worker_id AND lease_token=:token
        """), {"expires": expires, "worker_id": worker_id, "token": lease_token, "id": job_id})
        conn.execute(text("UPDATE core.jobs SET heartbeat_at=:now WHERE id=:id"),
                     {"now": now, "id": job_id})
    return {"lease_expires_at": expires.isoformat()}


def update_progress(job_id, worker_id, lease_token, progress, result=None, error_details=None):
    authorize_worker(job_id, worker_id, lease_token)
    progress = round(float(progress), 2)
    if progress < 0 or progress > 100:
        raise ApiError(422, "VALIDATION_FAILED", "Progress must be between 0 and 100.")
    with engine.begin() as conn:
        job = conn.execute(text(
            "SELECT test_id,component FROM core.jobs WHERE id=:id"
        ), {"id": job_id}).mappings().first()
        if not job:
            raise ApiError(404, "NOT_FOUND", "Job was not found.")
        conn.execute(text("""
            UPDATE core.jobs SET progress=:progress,
                                heartbeat_at=:now,status=CASE WHEN status='PENDING' THEN 'RUNNING' ELSE status END
            WHERE id=:id
        """), {
            "progress": progress,
            "now": utcnow(), "id": job_id,
        })
        if result is not None:
            conn.execute(text("UPDATE core.jobs SET result=CAST(:result AS json) WHERE id=:id"),
                         {"result": json.dumps(result), "id": job_id})
        if error_details is not None:
            conn.execute(text("UPDATE core.jobs SET error_details=CAST(:error_details AS json) WHERE id=:id"),
                         {"error_details": json.dumps(error_details), "id": job_id})
        if job["component"] == "rag" and job["test_id"] is not None and isinstance(result, dict):
            test_schema = schema_name(job["test_id"])
            embedding_run = conn.execute(text(f'''
                SELECT embedding_index_id FROM "{test_schema}".embedding_runs
                WHERE core_job_id=:job_id
            '''), {"job_id": job_id}).mappings().first()
            token_usage = result.get("token_usage")
            token_usage_json = json.dumps(token_usage) if isinstance(token_usage, dict) else None
            metrics = {
                "processed_document_count": result.get("processed_documents"),
                "api_request_count": result.get("api_requests"),
                "retry_count": result.get("retry_count"),
                "cache_reuse_count": result.get("cache_reuse_count"),
                "actual_dimensions": result.get("actual_dimensions"),
                "provider_duration_seconds": result.get("provider_execution_seconds"),
                "token_usage": token_usage_json,
            }
            for key, value in metrics.items():
                if key != "token_usage" and value is not None:
                    if key == "provider_duration_seconds":
                        if (
                            isinstance(value, bool)
                            or not isinstance(value, (int, float))
                            or not math.isfinite(value)
                            or value < 0
                        ):
                            raise ApiError(
                                422, "VALIDATION_FAILED",
                                "Invalid embedding progress field: provider_duration_seconds.",
                            )
                        continue
                    minimum = 1 if key == "actual_dimensions" else 0
                    maximum = 16000 if key == "actual_dimensions" else 10000000
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, int)
                        or not minimum <= value <= maximum
                    ):
                        raise ApiError(422, "VALIDATION_FAILED", f"Invalid embedding progress field: {key}.")
            conn.execute(text(f'''
                UPDATE "{test_schema}".embedding_runs
                SET processed_document_count=COALESCE(:processed_document_count,processed_document_count),
                    api_request_count=COALESCE(:api_request_count,api_request_count),
                    retry_count=COALESCE(:retry_count,retry_count),
                    cache_reuse_count=COALESCE(:cache_reuse_count,cache_reuse_count),
                    actual_dimensions=COALESCE(:actual_dimensions,actual_dimensions),
                provider_duration_seconds=COALESCE(
                    :provider_duration_seconds,provider_duration_seconds
                ),
                token_usage=COALESCE(CAST(:token_usage AS jsonb),token_usage)
                WHERE core_job_id=:job_id AND status IN ('PENDING','RUNNING')
            '''), {**metrics, "job_id": job_id})
            if embedding_run and (
                metrics["processed_document_count"] is not None
                or metrics["actual_dimensions"] is not None
            ):
                conn.execute(text(f'''
                    UPDATE "{test_schema}".embedding_indexes
                    SET vector_count=COALESCE(:vector_count,vector_count),
                        actual_dimensions=COALESCE(:actual_dimensions,actual_dimensions)
                    WHERE embedding_index_id=:index_id AND status='BUILDING'
                '''), {
                    "vector_count": metrics["processed_document_count"],
                    "actual_dimensions": metrics["actual_dimensions"],
                    "index_id": embedding_run["embedding_index_id"],
                })
    return get_job(job_id)


def cancel_job(job_id):
    job_id = validate_uuid(job_id)
    with engine.begin() as conn:
        row = conn.execute(text(
            "SELECT status FROM core.jobs WHERE id=:id FOR UPDATE"
        ), {"id": job_id}).first()
        if not row:
            raise ApiError(404, "NOT_FOUND", "Job was not found.")
        if row.status in ("COMPLETED", "FAILED", "CANCELLED"):
            raise ApiError(409, "STATE_CONFLICT", "Terminal jobs cannot be cancelled.")
        conn.execute(text("""
            UPDATE core.jobs SET status='CANCELLING',cancellation_requested=true
            WHERE id=:id
        """), {"id": job_id})
    return get_job(job_id)


def finish_job(job_id, worker_id, lease_token, status, result=None, error_details=None):
    authorize_worker(job_id, worker_id, lease_token)
    now = utcnow()
    if status not in ("COMPLETED", "FAILED", "CANCELLED"):
        raise ApiError(422, "VALIDATION_FAILED", "Invalid terminal status.")
    with engine.begin() as conn:
        row = conn.execute(text(
            "SELECT status FROM core.jobs WHERE id=:id FOR UPDATE"
        ), {"id": job_id}).first()
        if not row:
            raise ApiError(404, "NOT_FOUND", "Job was not found.")
        if row.status in ("COMPLETED", "FAILED", "CANCELLED"):
            raise ApiError(409, "STATE_CONFLICT", "Terminal states cannot be changed.")
        conn.execute(text("""
            UPDATE core.jobs
            SET status=CAST(:status AS VARCHAR),progress=CASE WHEN :completed THEN 100 ELSE progress END,
                finished_at=:now
            WHERE id=:id
        """), {
            "status": status, "completed": status == "COMPLETED",
            "now": now, "id": job_id,
        })
        if result is not None:
            conn.execute(text("UPDATE core.jobs SET result=CAST(:result AS json) WHERE id=:id"),
                         {"result": json.dumps(result), "id": job_id})
        if error_details is not None:
            conn.execute(text("UPDATE core.jobs SET error_details=CAST(:error_details AS json) WHERE id=:id"),
                         {"error_details": json.dumps(error_details), "id": job_id})
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:id"), {"id": job_id})
    return get_job(job_id)


def publish_dataset(test_id, job_id, worker_id, lease_token, mode, publication):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    if mode not in ("REPLACE", "APPEND"):
        raise ApiError(422, "VALIDATION_FAILED", "Dataset mode must be REPLACE or APPEND.")
    authorize_worker(job_id, worker_id, lease_token)
    now = utcnow()
    with engine.begin() as conn:
        test_row = conn.execute(text(
            "SELECT id,dataset_revision,schema_name FROM core.test_environments WHERE id=:id FOR UPDATE"
        ), {"id": test_id}).first()
        job_row = conn.execute(text(
            "SELECT test_id,status,cancellation_requested FROM core.jobs WHERE id=:id FOR UPDATE"
        ), {"id": job_id}).first()
        if not test_row or not job_row:
            raise ApiError(404, "NOT_FOUND", "Test or job was not found.")
        if str(job_row.test_id) != str(test_id):
            raise ApiError(409, "STATE_CONFLICT", "Job belongs to a different test.")
        if job_row.status not in ("PENDING", "RUNNING") or job_row.cancellation_requested:
            raise ApiError(409, "STATE_CONFLICT", "The job cannot publish a dataset.")
        revision = test_row.dataset_revision + 1
        name = test_row.schema_name
        if not re.fullmatch(r"^test_[0-9a-f]{32}$", name):
            raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "The test schema name is invalid.")

        users = publication.get("users", [])
        observations = publication.get("observations", [])
        ground_truth = publication.get("ground_truth", [])
        route_snapshots = publication.get("route_snapshots", [])
        generation_run = publication.get("generation_run")
        if not isinstance(users, list) or not isinstance(observations, list):
            raise ApiError(422, "VALIDATION_FAILED", "Publication users and observations must be arrays.")
        if not isinstance(generation_run, dict):
            raise ApiError(422, "VALIDATION_FAILED", "Generation run metadata is required.")
        job_result = publication_job_result(publication, revision, mode)
        user_ids = [str(validate_uuid(user["id"])) for user in users]
        existing_users = {}
        if user_ids:
            existing_rows = conn.execute(
                text(f'''
                    SELECT id, first_name, last_name, display_name, driver_code
                    FROM "{name}".users WHERE id IN :driver_ids
                ''').bindparams(bindparam("driver_ids", expanding=True)),
                {"driver_ids": [validate_uuid(value) for value in user_ids]},
            ).mappings().all()
            existing_users = {
                str(row["id"]): dict(row)
                for row in existing_rows
            }

        if mode == "REPLACE":
            conn.execute(text(f'DELETE FROM "{name}".ground_truth_events'))
            conn.execute(text(f'DELETE FROM "{name}".location_history'))
            conn.execute(text(f'DELETE FROM "{name}".users'))
            conn.execute(text(f'DELETE FROM "{name}".route_snapshots'))
            conn.execute(text(f'DELETE FROM "{name}".generation_runs'))

        for snapshot in route_snapshots:
            conn.execute(text(f'''
                INSERT INTO "{name}".route_snapshots
                (id,provider,provider_request,provider_response_hash,geometry_geojson,road_attributes,created_at)
                VALUES (:id,:provider,CAST(:provider_request AS jsonb),:provider_hash,
                        CAST(:geometry AS jsonb),CAST(:road_attributes AS jsonb),CAST(:created_at AS timestamptz))
                ON CONFLICT (id) DO NOTHING
            '''), {
                "id": snapshot["id"], "provider": snapshot["provider"],
                "provider_request": json.dumps(snapshot["provider_request"]),
                "provider_hash": snapshot["provider_response_hash"],
                "geometry": json.dumps(snapshot["geometry_geojson"]),
                "road_attributes": json.dumps(snapshot["road_attributes"]),
                "created_at": snapshot["created_at"],
            })

        run_id = validate_uuid(generation_run["id"])
        conn.execute(text(f'''
            INSERT INTO "{name}".generation_runs
            (id,dataset_revision,mode,seed,generator_version,configuration_version,configuration,
             route_snapshot_ids,status,started_at,finished_at)
            VALUES (:id,:revision,:mode,:seed,:generator_version,:configuration_version,
                    CAST(:configuration AS jsonb),CAST(:route_snapshot_ids AS uuid[]),:status,
                    CAST(:started_at AS timestamptz),CAST(:finished_at AS timestamptz))
        '''), {
            "id": str(run_id), "revision": revision, "mode": mode,
            "seed": generation_run["seed"], "generator_version": generation_run["generator_version"],
            "configuration_version": generation_run["configuration_version"],
            "configuration": json.dumps(generation_run["configuration"]),
            "route_snapshot_ids": "{" + ",".join(generation_run["route_snapshot_ids"]) + "}",
            "status": "COMPLETED", "started_at": generation_run["started_at"],
            "finished_at": generation_run["finished_at"],
        })

        allocated_codes = allocate_driver_codes(
            conn,
            name,
            [driver_id for driver_id in user_ids if driver_id not in existing_users],
        )
        for user in users:
            driver_id = str(validate_uuid(user["id"]))
            existing = existing_users.get(driver_id)
            conn.execute(text(f'''
                INSERT INTO "{name}".users
                    (id, first_name, last_name, display_name, driver_code)
                VALUES (:id, :first_name, :last_name, :display_name, :driver_code)
                ON CONFLICT (id) DO NOTHING
            '''), {
                "id": user["id"],
                "first_name": existing["first_name"] if existing else user.get("first_name"),
                "last_name": existing["last_name"] if existing else user.get("last_name"),
                "display_name": existing["display_name"] if existing else user["display_name"],
                "driver_code": (
                    existing["driver_code"]
                    if existing and existing["driver_code"]
                    else allocated_codes.get(driver_id)
                ),
            })
        if user_ids:
            published_users = conn.execute(
                text(f'''
                    SELECT id, first_name, last_name, display_name, driver_code
                    FROM "{name}".users WHERE id IN :driver_ids
                ''').bindparams(bindparam("driver_ids", expanding=True)),
                {"driver_ids": [validate_uuid(value) for value in user_ids]},
            ).mappings().all()
            identity_by_id = {
                str(row["id"]): {
                    "driver_id": str(row["id"]),
                    "first_name": row["first_name"],
                    "last_name": row["last_name"],
                    "display_name": row["display_name"],
                    "driver_code": row["driver_code"],
                }
                for row in published_users
            }
            for statistic in job_result.get("driver_statistics", []):
                identity = identity_by_id.get(statistic.get("driver_id"))
                if identity is not None:
                    statistic.update(identity)
        if mode == "APPEND":
            # Publication is fenced by the Core job lock; remapped IDs are enforced by Generator.
            pass
        for observation in observations:
            conn.execute(text(f'''
                INSERT INTO "{name}".location_history(driver_id,recorded_at,latitude,longitude)
                VALUES (:driver_id,CAST(:recorded_at AS timestamptz),:latitude,:longitude)
                ON CONFLICT (driver_id,recorded_at) DO NOTHING
            '''), observation)
        for event in ground_truth:
            conn.execute(text(f'''
                INSERT INTO "{name}".ground_truth_events
                (id,generation_run_id,dataset_revision,driver_id,event_type,started_at,ended_at,attributes)
                VALUES (:id,:generation_run_id,:dataset_revision,:driver_id,:event_type,
                        CAST(:started_at AS timestamptz),CAST(:ended_at AS timestamptz),
                        CAST(:attributes AS jsonb))
            '''), {
                "id": event["id"], "generation_run_id": str(run_id),
                "dataset_revision": revision, "driver_id": event["driver_id"],
                "event_type": event["event_type"], "started_at": event["started_at"],
                "ended_at": event.get("ended_at"), "attributes": json.dumps(event.get("attributes", {})),
            })

        current_identity = _analysis_identity_checksum(conn, name)
        conn.execute(text(f'''
            UPDATE "{name}".embedding_indexes
            SET status='STALE'
            WHERE status='READY'
              AND (
                  dataset_revision<>:revision
                  OR driver_identity_snapshot_checksum<>:identity_checksum
              )
        '''), {
            "revision": revision,
            "identity_checksum": current_identity,
        })
        conn.execute(text("""
            UPDATE core.test_environments
            SET dataset_revision=:revision,status='READY',updated_at=:now
            WHERE id=:id
        """), {"revision": revision, "now": now, "id": test_id})
        conn.execute(text("""
            UPDATE core.jobs SET status='COMPLETED',progress=100,result=CAST(:result AS json),
                                finished_at=:now
            WHERE id=:id
        """), {"result": json.dumps(job_result), "now": now, "id": job_id})
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:id"), {"id": job_id})
    return {"test_id": str(test_id), "dataset_revision": revision, "mode": mode}


def _analysis_identity_checksum(conn, test_schema):
    rows = conn.execute(text(f'''
        SELECT id, first_name, last_name, display_name, driver_code
        FROM "{test_schema}".users
        ORDER BY id
    ''')).mappings()
    payload = [
        {
            "driver_id": str(row["id"]),
            "first_name": row["first_name"],
            "last_name": row["last_name"],
            "display_name": row["display_name"],
            "driver_code": row["driver_code"],
        }
        for row in rows
    ]
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _analysis_json_hash(payload):
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _analysis_worker_row(
    conn, test_id, job_id, worker_id, lease_token, *, allow_cancelling=False
):
    now = utcnow()
    row = conn.execute(text("""
        SELECT j.test_id,j.component,j.status,j.cancellation_requested,
               l.worker_id,l.lease_token,l.expires_at
        FROM core.jobs j
        JOIN core.test_locks l ON l.job_id=j.id
        WHERE j.id=:job_id
        FOR UPDATE OF j,l
    """), {"job_id": job_id}).mappings().first()
    if not row:
        raise ApiError(409, "STALE_WORKER", "The worker no longer owns an active lease.")
    if (
        str(row["test_id"]) != str(test_id)
        or str(row["worker_id"]) != str(worker_id)
        or str(row["lease_token"]) != str(lease_token)
        or row["expires_at"] <= now
    ):
        raise ApiError(409, "STALE_WORKER", "Worker, test, or lease token does not match.")
    if row["component"] != "analyzer":
        raise ApiError(409, "STATE_CONFLICT", "The job is not an Analyzer job.")
    active_statuses = ("PENDING", "RUNNING", "CANCELLING") if allow_cancelling else ("PENDING", "RUNNING")
    if (
        row["status"] not in active_statuses
        or (row["cancellation_requested"] and not allow_cancelling)
    ):
        raise ApiError(409, "STATE_CONFLICT", "The analysis job cannot publish results.")
    return row


def _embedding_worker_row(
    conn, test_id, job_id, worker_id, lease_token, *, allow_cancelling=False
):
    now = utcnow()
    row = conn.execute(text("""
        SELECT j.test_id,j.component,j.status,j.cancellation_requested,
               l.worker_id,l.lease_token,l.expires_at
        FROM core.jobs j
        JOIN core.test_locks l ON l.job_id=j.id
        WHERE j.id=:job_id
        FOR UPDATE OF j,l
    """), {"job_id": job_id}).mappings().first()
    if not row:
        raise ApiError(409, "STALE_WORKER", "The worker no longer owns an active lease.")
    if (
        str(row["test_id"]) != str(test_id)
        or str(row["worker_id"]) != str(worker_id)
        or str(row["lease_token"]) != str(lease_token)
        or row["expires_at"] <= now
    ):
        raise ApiError(409, "STALE_WORKER", "Worker, test, or lease token does not match.")
    if row["component"] != "rag":
        raise ApiError(409, "STATE_CONFLICT", "The job is not a RAG embedding job.")
    statuses = ("PENDING", "RUNNING", "CANCELLING") if allow_cancelling else ("PENDING", "RUNNING")
    if (
        row["status"] not in statuses
        or (row["cancellation_requested"] and not allow_cancelling)
    ):
        raise ApiError(409, "STATE_CONFLICT", "The embedding job cannot continue.")
    return row


def register_embedding_run(
    test_id, job_id, worker_id, lease_token, run_id, corpus_id, configuration
):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    corpus_id = validate_uuid(corpus_id)
    if not isinstance(configuration, dict):
        raise ApiError(422, "VALIDATION_FAILED", "Embedding configuration must be an object.")
    required = (
        "provider_id", "model_id", "requested_dimensions", "batch_size",
        "max_batch_tokens", "max_document_tokens", "max_documents",
        "request_timeout_seconds", "retry_count",
        "distance_metric", "input_construction_policy",
        "input_construction_version", "api_base_url",
    )
    if set(configuration) != set(required):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "Embedding configuration contains unsupported fields.",
        )
    integer_ranges = {
        "requested_dimensions": (1, 16000),
        "batch_size": (1, 2048),
        "max_batch_tokens": (1, 300000),
        "max_document_tokens": (1, 8192),
        "max_documents": (1, 10000),
        "request_timeout_seconds": (1, 300),
        "retry_count": (0, 5),
    }
    for key, (minimum, maximum) in integer_ranges.items():
        value = configuration[key]
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ApiError(422, "VALIDATION_FAILED", f"Invalid embedding configuration field: {key}.")
    for key, maximum in (("provider_id", 64), ("model_id", 128), ("api_base_url", 512)):
        if not isinstance(configuration[key], str) or not configuration[key] or len(configuration[key]) > maximum:
            raise ApiError(422, "VALIDATION_FAILED", f"Invalid embedding configuration field: {key}.")
    try:
        endpoint = urlsplit(configuration["api_base_url"])
        endpoint_hostname = endpoint.hostname
        endpoint.port
    except ValueError as error:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "Embedding provider endpoint is not a valid HTTPS URL.",
        ) from error
    if (
        endpoint.scheme != "https"
        or not endpoint_hostname
        or any(character.isspace() for character in endpoint.netloc)
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
    ):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "Embedding provider endpoints must use HTTPS without credentials or query values.",
        )
    if (
        configuration["distance_metric"] != "cosine"
        or configuration["input_construction_policy"] != "content-only"
        or configuration["input_construction_version"] != "1.0.0"
    ):
        raise ApiError(422, "VALIDATION_FAILED", "Unsupported embedding policy or distance metric.")

    now = utcnow()
    with engine.begin() as conn:
        _embedding_worker_row(conn, test_id, job_id, worker_id, lease_token)
        test = conn.execute(text("""
            SELECT schema_name,dataset_revision,status
            FROM core.test_environments WHERE id=:test_id FOR UPDATE
        """), {"test_id": test_id}).mappings().first()
        if not test:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        name = schema_name(test_id)
        if test["schema_name"] != name or test["status"] != "READY":
            raise ApiError(409, "STATE_CONFLICT", "The selected test environment is not ready.")
        current_identity = _analysis_identity_checksum(conn, name)
        corpus = conn.execute(text(f'''
            SELECT corpus_id,dataset_revision,driver_identity_snapshot_checksum,
                   corpus_checksum,document_count,status
            FROM "{name}".document_corpora
            WHERE corpus_id=:corpus_id
            FOR SHARE
        '''), {"corpus_id": corpus_id}).mappings().first()
        if not corpus or corpus["status"] != "PUBLISHED":
            raise ApiError(404, "NOT_FOUND", "A published semantic corpus was not found.")
        if (
            corpus["dataset_revision"] != test["dataset_revision"]
            or corpus["driver_identity_snapshot_checksum"] != current_identity
        ):
            raise ApiError(409, "STATE_CONFLICT", "The selected semantic corpus is stale.")
        published_run = conn.execute(text(f'''
            SELECT 1 FROM "{name}".analysis_run_corpora rc
            JOIN "{name}".analysis_runs ar USING (analysis_run_id)
            WHERE rc.corpus_id=:corpus_id
              AND ar.status='COMPLETED'
              AND ar.publication_status='PUBLISHED'
            LIMIT 1
        '''), {"corpus_id": corpus_id}).first()
        if not published_run:
            raise ApiError(409, "STATE_CONFLICT", "The semantic corpus has no completed published analysis run.")
        actual_document_count = conn.execute(text(f'''
            SELECT COUNT(*) FROM "{name}".semantic_documents
            WHERE corpus_id=:corpus_id
        '''), {"corpus_id": corpus_id}).scalar_one()
        if actual_document_count != corpus["document_count"]:
            raise ApiError(409, "STATE_CONFLICT", "Published corpus document count is inconsistent.")
        if actual_document_count > configuration["max_documents"]:
            raise ApiError(422, "VALIDATION_FAILED", "Corpus exceeds the configured document ingestion limit.")

        config_checksum = _analysis_json_hash(configuration)
        identity = {
            "corpus_id": str(corpus_id),
            "corpus_checksum": corpus["corpus_checksum"],
            "provider_id": configuration["provider_id"],
            "model_id": configuration["model_id"],
            "model_version": None,
            "requested_dimensions": configuration["requested_dimensions"],
            "configuration_checksum": config_checksum,
            "input_construction_policy": configuration["input_construction_policy"],
            "input_construction_version": configuration["input_construction_version"],
        }
        identity_checksum = _analysis_json_hash(identity)
        index_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"gps-track-rag.embedding-index.v1:{identity_checksum}",
        )
        index = conn.execute(text(f'''
            SELECT embedding_index_id,status,actual_dimensions,vector_count
            FROM "{name}".embedding_indexes
            WHERE identity_checksum=:identity_checksum
            FOR UPDATE
        '''), {"identity_checksum": identity_checksum}).mappings().first()
        if index and index["embedding_index_id"] != index_id:
            raise ApiError(500, "PERSISTENCE_ERROR", "Embedding index identity is inconsistent.")

        reused = False
        if index and index["status"] == "READY":
            vector_state = conn.execute(text(f'''
                SELECT COUNT(*) AS vector_count,
                       COUNT(*) FILTER (
                           WHERE e.document_content_checksum=d.content_checksum
                             AND e.vector_dimensions=:dimensions
                       ) AS compatible_count
                FROM "{name}".document_embeddings e
                JOIN "{name}".semantic_documents d
                  ON d.corpus_id=e.corpus_id AND d.document_id=e.document_id
                WHERE e.embedding_index_id=:index_id AND e.corpus_id=:corpus_id
            '''), {
                "dimensions": configuration["requested_dimensions"],
                "index_id": index_id,
                "corpus_id": corpus_id,
            }).mappings().one()
            reused = (
                vector_state["vector_count"] == actual_document_count
                and vector_state["compatible_count"] == actual_document_count
                and index["vector_count"] == actual_document_count
                and index["actual_dimensions"] == configuration["requested_dimensions"]
            )
            if not reused:
                conn.execute(text(f'''
                    UPDATE "{name}".embedding_indexes
                    SET status='STALE'
                    WHERE embedding_index_id=:index_id AND status='READY'
                '''), {"index_id": index_id})
                raise ApiError(409, "PERSISTENCE_ERROR", "The stored embedding index failed integrity checks.")

        if not index:
            conn.execute(text(f'''
                INSERT INTO "{name}".embedding_indexes
                (embedding_index_id,identity_checksum,corpus_id,dataset_revision,
                 corpus_checksum,driver_identity_snapshot_checksum,provider_id,model_id,
                 requested_dimensions,effective_configuration,configuration_checksum,
                 input_construction_policy,input_construction_version,distance_metric,
                 expected_document_count,status,created_at)
                VALUES (:index_id,:identity_checksum,:corpus_id,:revision,:corpus_checksum,
                 :identity_checksum_snapshot,:provider_id,:model_id,:dimensions,
                 CAST(:configuration AS jsonb),:configuration_checksum,:input_policy,
                 :input_version,'cosine',:document_count,'BUILDING',:now)
            '''), {
                "index_id": index_id,
                "identity_checksum": identity_checksum,
                "corpus_id": corpus_id,
                "revision": corpus["dataset_revision"],
                "corpus_checksum": corpus["corpus_checksum"],
                "identity_checksum_snapshot": current_identity,
                "provider_id": configuration["provider_id"],
                "model_id": configuration["model_id"],
                "dimensions": configuration["requested_dimensions"],
                "configuration": json.dumps(configuration, ensure_ascii=False),
                "configuration_checksum": config_checksum,
                "input_policy": configuration["input_construction_policy"],
                "input_version": configuration["input_construction_version"],
                "document_count": actual_document_count,
                "now": now,
            })
        elif not reused:
            conn.execute(text(f'''
                UPDATE "{name}".embedding_indexes
                SET status='BUILDING',expected_document_count=:document_count
                WHERE embedding_index_id=:index_id
            '''), {"document_count": actual_document_count, "index_id": index_id})

        conn.execute(text(f'''
            INSERT INTO "{name}".embedding_runs
            (embedding_run_id,core_job_id,embedding_index_id,corpus_id,dataset_revision,
             corpus_checksum,driver_identity_snapshot_checksum,provider_id,model_id,
             requested_dimensions,effective_configuration,configuration_checksum,
             input_construction_policy,input_construction_version,expected_document_count,
             processed_document_count,cache_reuse_count,token_usage,status,
             publication_status,created_at,started_at,completed_at,duration_seconds)
            VALUES (:run_id,:job_id,:index_id,:corpus_id,:revision,:corpus_checksum,
             :identity_checksum,:provider_id,:model_id,:dimensions,
             CAST(:configuration AS jsonb),:configuration_checksum,:input_policy,
             :input_version,:document_count,:processed,:cache_reuse,
             CAST(:token_usage AS jsonb),:status,:publication_status,:now,
             :started_at,:completed_at,:duration)
        '''), {
            "run_id": run_id,
            "job_id": job_id,
            "index_id": index_id,
            "corpus_id": corpus_id,
            "revision": corpus["dataset_revision"],
            "corpus_checksum": corpus["corpus_checksum"],
            "identity_checksum": current_identity,
            "provider_id": configuration["provider_id"],
            "model_id": configuration["model_id"],
            "dimensions": configuration["requested_dimensions"],
            "configuration": json.dumps(configuration, ensure_ascii=False),
            "configuration_checksum": config_checksum,
            "input_policy": configuration["input_construction_policy"],
            "input_version": configuration["input_construction_version"],
            "document_count": actual_document_count,
            "processed": actual_document_count if reused else 0,
            "cache_reuse": actual_document_count if reused else 0,
            "token_usage": json.dumps({"estimated_tokens": 0, "local_tokens": 0, "provider_reported_tokens": 0}),
            "status": "COMPLETED" if reused else "PENDING",
            "publication_status": "PUBLISHED" if reused else "PENDING",
            "now": now,
            "started_at": now if reused else None,
            "completed_at": now if reused else None,
            "duration": 0 if reused else None,
        })
        if reused:
            result = {
                "embedding_run_id": str(run_id),
                "embedding_index_id": str(index_id),
                "stage": "COMPATIBLE_INDEX_REUSED",
                "processed_documents": actual_document_count,
                "cache_reuse_count": actual_document_count,
                "api_requests": 0,
            }
            conn.execute(text("""
                UPDATE core.jobs
                SET status='COMPLETED',progress=100,result=CAST(:result AS json),
                    finished_at=:now
                WHERE id=:job_id
            """), {"result": json.dumps(result), "now": now, "job_id": job_id})
            conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:job_id"), {"job_id": job_id})
        return {
            "embedding_run_id": str(run_id),
            "embedding_index_id": str(index_id),
            "identity_checksum": identity_checksum,
            "configuration_checksum": config_checksum,
            "status": "COMPLETED" if reused else "PENDING",
            "reused": reused,
            "expected_document_count": actual_document_count,
        }


def publish_embedding_run(test_id, job_id, worker_id, lease_token, run_id, index_id):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    index_id = validate_uuid(index_id)
    now = utcnow()
    with engine.begin() as conn:
        worker = _embedding_worker_row(conn, test_id, job_id, worker_id, lease_token)
        test = conn.execute(text("""
            SELECT schema_name,dataset_revision,status
            FROM core.test_environments WHERE id=:test_id FOR UPDATE
        """), {"test_id": test_id}).mappings().first()
        if not test or test["status"] != "READY":
            raise ApiError(409, "STATE_CONFLICT", "The selected test environment is not ready.")
        name = schema_name(test_id)
        if test["schema_name"] != name:
            raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test schema metadata is inconsistent.")
        if worker["cancellation_requested"]:
            raise ApiError(409, "STATE_CONFLICT", "A cancelled embedding job cannot be published.")
        current_identity = _analysis_identity_checksum(conn, name)
        row = conn.execute(text(f'''
            SELECT r.*,i.identity_checksum,i.actual_dimensions AS index_dimensions,
                   i.expected_document_count,i.vector_count,i.status AS index_status,
                   c.dataset_revision AS current_corpus_revision,
                   c.driver_identity_snapshot_checksum AS current_corpus_identity,
                   c.corpus_checksum AS current_corpus_checksum,
                   c.document_count AS current_document_count,c.status AS corpus_status
            FROM "{name}".embedding_runs r
            JOIN "{name}".embedding_indexes i USING (embedding_index_id)
            JOIN "{name}".document_corpora c ON c.corpus_id=r.corpus_id
            WHERE r.embedding_run_id=:run_id AND r.core_job_id=:job_id
              AND i.embedding_index_id=:index_id
            FOR UPDATE OF r,i
        '''), {"run_id": run_id, "job_id": job_id, "index_id": index_id}).mappings().first()
        if not row:
            raise ApiError(404, "NOT_FOUND", "Embedding run was not found.")
        if row["status"] not in ("PENDING", "RUNNING") or row["index_status"] != "BUILDING":
            raise ApiError(409, "STATE_CONFLICT", "Embedding run is not publishable.")
        if (
            row["dataset_revision"] != test["dataset_revision"]
            or row["current_corpus_revision"] != test["dataset_revision"]
            or row["driver_identity_snapshot_checksum"] != current_identity
            or row["current_corpus_identity"] != current_identity
            or row["corpus_checksum"] != row["current_corpus_checksum"]
            or row["corpus_status"] != "PUBLISHED"
        ):
            raise ApiError(409, "STATE_CONFLICT", "The source corpus changed during embedding ingestion.")
        association = conn.execute(text(f'''
            SELECT 1 FROM "{name}".analysis_run_corpora rc
            JOIN "{name}".analysis_runs ar USING (analysis_run_id)
            WHERE rc.corpus_id=:corpus_id AND ar.status='COMPLETED'
              AND ar.publication_status='PUBLISHED'
            LIMIT 1
        '''), {"corpus_id": row["corpus_id"]}).first()
        if not association:
            raise ApiError(409, "STATE_CONFLICT", "The source analysis run is no longer published.")
        if (
            row["expected_document_count"] != row["current_document_count"]
            or row["expected_document_count"] != row["processed_document_count"]
            or row["expected_document_count"] != row["vector_count"]
            or row["actual_dimensions"] != row["requested_dimensions"]
            or row["index_dimensions"] != row["requested_dimensions"]
        ):
            raise ApiError(409, "PERSISTENCE_ERROR", "Embedding publication is incomplete or dimensionally inconsistent.")
        vector_check = conn.execute(text(f'''
            SELECT COUNT(*) AS vector_count,
                   COUNT(DISTINCT e.document_id) AS document_count,
                   COUNT(*) FILTER (
                       WHERE e.document_content_checksum=d.content_checksum
                         AND e.vector_dimensions=:dimensions
                   ) AS compatible_count
            FROM "{name}".document_embeddings e
            JOIN "{name}".semantic_documents d
              ON d.corpus_id=e.corpus_id AND d.document_id=e.document_id
            WHERE e.embedding_index_id=:index_id AND e.corpus_id=:corpus_id
        '''), {
            "dimensions": row["requested_dimensions"],
            "index_id": index_id,
            "corpus_id": row["corpus_id"],
        }).mappings().one()
        if (
            vector_check["vector_count"] != row["expected_document_count"]
            or vector_check["document_count"] != row["expected_document_count"]
            or vector_check["compatible_count"] != row["expected_document_count"]
        ):
            raise ApiError(409, "PERSISTENCE_ERROR", "Embedding vectors do not match every published document.")
        conn.execute(text(f'''
            UPDATE "{name}".embedding_indexes
            SET status='READY',vector_count=:vector_count,ready_at=:now
            WHERE embedding_index_id=:index_id
        '''), {"vector_count": vector_check["vector_count"], "now": now, "index_id": index_id})
        conn.execute(text(f'''
            UPDATE "{name}".embedding_runs
            SET status='COMPLETED',publication_status='PUBLISHED',
                processed_document_count=:processed,completed_at=:now,
                duration_seconds=GREATEST(0,EXTRACT(EPOCH FROM (:now - started_at)))
            WHERE embedding_run_id=:run_id
        '''), {"processed": vector_check["vector_count"], "now": now, "run_id": run_id})
        result = {
            "embedding_run_id": str(run_id),
            "embedding_index_id": str(index_id),
            "stage": "PUBLISHED",
            "processed_documents": vector_check["vector_count"],
        }
        conn.execute(text("""
            UPDATE core.jobs
            SET status='COMPLETED',progress=100,result=CAST(:result AS json),
                finished_at=:now,heartbeat_at=:now
            WHERE id=:job_id
        """), {"result": json.dumps(result), "now": now, "job_id": job_id})
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:job_id"), {"job_id": job_id})
    return result


def finish_embedding_run(test_id, job_id, worker_id, lease_token, run_id, status, error_details=None):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    if status not in ("FAILED", "CANCELLED"):
        raise ApiError(422, "VALIDATION_FAILED", "Embedding runs can only fail or be cancelled.")
    details = error_details if isinstance(error_details, dict) else {}
    safe_details = {
        "code": str(details.get("code", "EMBEDDING_FAILED"))[:64],
        "message": str(details.get("message", "Embedding ingestion did not complete."))[:500],
    }
    now = utcnow()
    with engine.begin() as conn:
        worker = _embedding_worker_row(
            conn, test_id, job_id, worker_id, lease_token, allow_cancelling=True
        )
        terminal_status = "CANCELLED" if status == "CANCELLED" or worker["cancellation_requested"] else "FAILED"
        name = schema_name(test_id)
        run = conn.execute(text(f'''
            SELECT embedding_index_id FROM "{name}".embedding_runs
            WHERE embedding_run_id=:run_id AND core_job_id=:job_id
            FOR UPDATE
        '''), {"run_id": run_id, "job_id": job_id}).mappings().first()
        if not run:
            raise ApiError(404, "NOT_FOUND", "Embedding run was not found.")
        conn.execute(text(f'''
            UPDATE "{name}".embedding_runs
            SET status=:status,publication_status='REJECTED',
                failure_details=CAST(:details AS jsonb),completed_at=:now,
                duration_seconds=CASE WHEN started_at IS NULL THEN NULL
                    ELSE GREATEST(0,EXTRACT(EPOCH FROM (:now - started_at))) END
            WHERE embedding_run_id=:run_id
        '''), {
            "status": terminal_status,
            "details": json.dumps(safe_details),
            "now": now,
            "run_id": run_id,
        })
        conn.execute(text(f'''
            UPDATE "{name}".embedding_indexes
            SET status='FAILED'
            WHERE embedding_index_id=:index_id AND status='BUILDING'
        '''), {"index_id": run["embedding_index_id"]})
        conn.execute(text("""
            UPDATE core.jobs
            SET status=:status,finished_at=:now,
                error_details=CAST(:details AS json)
            WHERE id=:job_id
        """), {
            "status": terminal_status,
            "now": now,
            "details": json.dumps(safe_details),
            "job_id": job_id,
        })
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:job_id"), {"job_id": job_id})
    return {"embedding_run_id": str(run_id), "status": terminal_status}


def register_analysis_run(test_id, job_id, worker_id, lease_token, run_id, configuration):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    if not isinstance(configuration, dict):
        raise ApiError(422, "VALIDATION_FAILED", "Analysis configuration must be an object.")
    now = utcnow()
    with engine.begin() as conn:
        _analysis_worker_row(conn, test_id, job_id, worker_id, lease_token)
        test = conn.execute(text("""
            SELECT schema_name,dataset_revision FROM core.test_environments
            WHERE id=:test_id FOR UPDATE
        """), {"test_id": test_id}).mappings().first()
        if not test:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        expected_schema = schema_name(test_id)
        if test["schema_name"] != expected_schema:
            raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test schema metadata is inconsistent.")
        try:
            config = configuration["analysis_configuration"]
            analyzer_version = configuration["analyzer_version"]
        except KeyError as error:
            raise ApiError(422, "VALIDATION_FAILED", "Analysis configuration metadata is incomplete.") from error
        conn.execute(text(f'''
            INSERT INTO "{expected_schema}".analysis_runs
            (analysis_run_id,test_environment_id,job_id,dataset_revision,
             analyzer_version,effective_analysis_configuration,analysis_configuration_hash,
             enrichment_configuration,enrichment_configuration_hash,status,created_at)
            VALUES (:run_id,:test_id,:job_id,:revision,:version,CAST(:config AS jsonb),:config_hash,
                    CAST(:enrichment AS jsonb),:enrichment_hash,'PENDING',:now)
        '''), {
            "run_id": run_id,
            "test_id": test_id,
            "job_id": job_id,
            "revision": test["dataset_revision"],
            "version": analyzer_version,
            "config": json.dumps(config, ensure_ascii=False),
            "config_hash": _analysis_json_hash(config),
            "enrichment": json.dumps(configuration.get("enrichment_configuration", {}), ensure_ascii=False),
            "enrichment_hash": _analysis_json_hash(configuration.get("enrichment_configuration", {})),
            "now": now,
        })
    return {"analysis_run_id": str(run_id), "dataset_revision": test["dataset_revision"]}


def publish_analysis_run(
    test_id, job_id, worker_id, lease_token, run_id, publication
):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    if not isinstance(publication, dict):
        raise ApiError(422, "VALIDATION_FAILED", "Analysis publication must be an object.")
    now = utcnow()
    with engine.begin() as conn:
        _analysis_worker_row(conn, test_id, job_id, worker_id, lease_token)
        test = conn.execute(text("""
            SELECT schema_name,dataset_revision FROM core.test_environments
            WHERE id=:test_id FOR UPDATE
        """), {"test_id": test_id}).mappings().first()
        if not test:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        name = schema_name(test_id)
        if test["schema_name"] != name:
            raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test schema metadata is inconsistent.")

        run = publication.get("analysis_run")
        corpus = publication.get("corpus")
        events = publication.get("events")
        trips = publication.get("trips")
        summaries = publication.get("summaries")
        documents = publication.get("documents")
        if (
            not isinstance(run, dict)
            or not isinstance(corpus, dict)
            or not isinstance(events, list)
            or not isinstance(trips, list)
            or not isinstance(summaries, list)
            or not isinstance(documents, list)
        ):
            raise ApiError(422, "VALIDATION_FAILED", "Analysis publication is incomplete.")
        if str(validate_uuid(run.get("analysis_run_id"))) != str(run_id):
            raise ApiError(422, "VALIDATION_FAILED", "Analysis run ID does not match the job.")
        if run.get("dataset_revision") != test["dataset_revision"]:
            raise ApiError(409, "STATE_CONFLICT", "The source dataset revision changed during analysis.")
        current_identity_checksum = _analysis_identity_checksum(conn, name)
        if run.get("driver_identity_snapshot_checksum") != current_identity_checksum:
            raise ApiError(409, "STATE_CONFLICT", "The driver identity snapshot changed during analysis.")
        if not all(isinstance(item, dict) for group in (events, trips, summaries, documents) for item in group):
            raise ApiError(422, "VALIDATION_FAILED", "Analysis result collections must contain objects.")
        registered = conn.execute(text(f'''
            SELECT analysis_run_id,status,dataset_revision,
                   effective_analysis_configuration,analysis_configuration_hash,
                   analyzer_version
            FROM "{name}".analysis_runs
            WHERE analysis_run_id=:run_id AND job_id=:job_id
            FOR UPDATE
        '''), {"run_id": run_id, "job_id": job_id}).mappings().first()
        if not registered or registered["status"] not in ("PENDING", "RUNNING"):
            raise ApiError(409, "STATE_CONFLICT", "Analysis run is not publishable.")
        required_run_fields = (
            "input_observation_checksum", "driver_identity_snapshot_checksum",
            "analyzer_version", "analysis_configuration_hash", "result_checksum",
            "execution_started_at", "execution_finished_at",
        )
        if any(not run.get(field) for field in required_run_fields):
            raise ApiError(422, "VALIDATION_FAILED", "Analysis run metadata is incomplete.")
        if (
            run["analysis_configuration_hash"] != registered["analysis_configuration_hash"]
            or run["effective_analysis_configuration"] != registered["effective_analysis_configuration"]
            or run["analyzer_version"] != registered["analyzer_version"]
            or registered["dataset_revision"] != test["dataset_revision"]
        ):
            raise ApiError(409, "STATE_CONFLICT", "Analysis metadata differs from its registered job.")
        manifest = corpus.get("manifest")
        if not isinstance(manifest, dict):
            raise ApiError(422, "VALIDATION_FAILED", "Corpus manifest is missing.")
        if (
            manifest.get("dataset_revision") != test["dataset_revision"]
            or manifest.get("driver_identity_snapshot_checksum") != current_identity_checksum
            or manifest.get("document_count") != len(documents)
            or manifest.get("raw_observation_checksum") != run["input_observation_checksum"]
            or manifest.get("analysis_configuration_checksum") != run["analysis_configuration_hash"]
            or manifest.get("source_semantic_result_checksum") != run["result_checksum"]
        ):
            raise ApiError(409, "STATE_CONFLICT", "Corpus metadata does not match its source snapshot.")
        corpus_id = validate_uuid(corpus.get("corpus_id"))
        identity_checksum = run["driver_identity_snapshot_checksum"]
        strategy_id = manifest.get("chunking_strategy_id")
        strategy_version = manifest.get("chunking_strategy_version")
        corpus_checksum = manifest.get("semantic_corpus_checksum")
        if not strategy_id or not strategy_version or not corpus_checksum:
            raise ApiError(422, "VALIDATION_FAILED", "Corpus identity metadata is incomplete.")

        conn.execute(text(f'''
            UPDATE "{name}".analysis_runs SET
                dataset_revision=:revision,input_observation_checksum=:input_checksum,
                driver_identity_snapshot_checksum=:identity_checksum,
                analyzer_version=:analyzer_version,
                effective_analysis_configuration=CAST(:configuration AS jsonb),
                analysis_configuration_hash=:configuration_hash,
                detector_versions=CAST(:detector_versions AS jsonb),
                geographic_provider_version=:provider_version,
                geographic_dataset_checksum=:geographic_checksum,
                enrichment_configuration=CAST(:enrichment_configuration AS jsonb),
                enrichment_configuration_hash=:enrichment_hash,
                execution_started_at=CAST(:started_at AS timestamptz),
                execution_finished_at=CAST(:finished_at AS timestamptz),
                execution_duration_seconds=:duration,
                result_checksum=:result_checksum,
                result_statistics=CAST(:statistics AS jsonb),
                provider_warnings=CAST(:warnings AS jsonb),
                status='COMPLETED',publication_status='PUBLISHED'
            WHERE analysis_run_id=:run_id
        '''), {
            "revision": run["dataset_revision"],
            "input_checksum": run["input_observation_checksum"],
            "identity_checksum": identity_checksum,
            "analyzer_version": run["analyzer_version"],
            "configuration": json.dumps(run["effective_analysis_configuration"], ensure_ascii=False),
            "configuration_hash": run["analysis_configuration_hash"],
            "detector_versions": json.dumps(run.get("detector_versions", {}), ensure_ascii=False),
            "provider_version": run.get("geographic_provider_version"),
            "geographic_checksum": run.get("geographic_dataset_checksum"),
            "enrichment_configuration": json.dumps(run.get("enrichment_configuration", {}), ensure_ascii=False),
            "enrichment_hash": run.get("enrichment_configuration_hash"),
            "started_at": run["execution_started_at"],
            "finished_at": run["execution_finished_at"],
            "duration": run["execution_duration_seconds"],
            "result_checksum": run["result_checksum"],
            "statistics": json.dumps(run.get("result_statistics", {}), ensure_ascii=False),
            "warnings": json.dumps(run.get("provider_warnings", []), ensure_ascii=False),
            "run_id": run_id,
        })
        for event in events:
            try:
                conn.execute(text(f'''
                    INSERT INTO "{name}".analyzed_events
                    (analysis_run_id,event_id,driver_id,event_type,started_at,ended_at,
                     duration_seconds,distance_meters,evidence_quality,payload)
                    VALUES (:run_id,:event_id,:driver_id,:event_type,
                            CAST(:started_at AS timestamptz),CAST(:ended_at AS timestamptz),
                            :duration,:distance,:quality,CAST(:payload AS jsonb))
            '''), {
                    "run_id": run_id,
                    "event_id": validate_uuid(event["event_id"]),
                    "driver_id": validate_uuid(event["driver_id"]),
                    "event_type": event["event_type"],
                    "started_at": event["started_at"],
                    "ended_at": event["ended_at"],
                    "duration": event["duration_seconds"],
                    "distance": event.get("distance_meters"),
                    "quality": event["evidence_quality"],
                    "payload": json.dumps(event, ensure_ascii=False),
                })
            except (KeyError, TypeError, ValueError) as error:
                raise ApiError(422, "VALIDATION_FAILED", "An analyzed event is malformed.") from error
        for trip in trips:
            try:
                conn.execute(text(f'''
                    INSERT INTO "{name}".analyzed_trips
                    (analysis_run_id,trip_id,driver_id,started_at,ended_at,payload)
                    VALUES (:run_id,:trip_id,:driver_id,CAST(:started_at AS timestamptz),
                            CAST(:ended_at AS timestamptz),CAST(:payload AS jsonb))
                '''), {
                    "run_id": run_id,
                    "trip_id": validate_uuid(trip["trip_id"]),
                    "driver_id": validate_uuid(trip["driver_id"]),
                    "started_at": trip["started_at"],
                    "ended_at": trip["ended_at"],
                    "payload": json.dumps(trip, ensure_ascii=False),
                })
            except (KeyError, TypeError, ValueError) as error:
                raise ApiError(422, "VALIDATION_FAILED", "An inferred trip is malformed.") from error
        for summary in summaries:
            record = summary.get("record")
            summary_type = summary.get("summary_type")
            if not isinstance(record, dict) or summary_type not in ("DAILY", "DRIVER_PERIOD"):
                raise ApiError(422, "VALIDATION_FAILED", "An analysis summary is malformed.")
            local_date = record.get("local_date") or record.get("period_start_date")
            conn.execute(text(f'''
                INSERT INTO "{name}".analysis_summaries
                (analysis_run_id,summary_id,driver_id,summary_type,local_date,started_at,ended_at,payload)
                VALUES (:run_id,:summary_id,:driver_id,:summary_type,CAST(:local_date AS date),
                        CAST(:started_at AS timestamptz),CAST(:ended_at AS timestamptz),
                        CAST(:payload AS jsonb))
            '''), {
                "run_id": run_id,
                "summary_id": validate_uuid(record["summary_id"]),
                "driver_id": validate_uuid(record["driver_id"]),
                "summary_type": summary_type,
                "local_date": local_date,
                "started_at": record["started_at"],
                "ended_at": record["ended_at"],
                "payload": json.dumps(record, ensure_ascii=False),
            })

        chunking_config = {
            "strategy_id": strategy_id,
            "strategy_version": strategy_version,
        }
        chunking_hash = _analysis_json_hash(chunking_config)
        conn.execute(text(f'''
            INSERT INTO "{name}".document_corpora
            (corpus_id,dataset_revision,driver_identity_snapshot_checksum,
             chunking_strategy_id,chunking_strategy_version,effective_chunking_configuration,
             chunking_configuration_hash,corpus_checksum,document_count,document_statistics,
             estimated_token_count,geographic_provenance,status,created_at,published_at)
            VALUES (:corpus_id,:revision,:identity_checksum,:strategy_id,:strategy_version,
                    CAST(:chunking_config AS jsonb),:chunking_hash,:corpus_checksum,:document_count,
                    CAST(:statistics AS jsonb),:token_count,CAST(:geographic AS jsonb),
                    'PUBLISHED',:now,:now)
            ON CONFLICT (corpus_id) DO NOTHING
        '''), {
            "corpus_id": corpus_id,
            "revision": run["dataset_revision"],
            "identity_checksum": identity_checksum,
            "strategy_id": strategy_id,
            "strategy_version": strategy_version,
            "chunking_config": json.dumps(chunking_config),
            "chunking_hash": chunking_hash,
            "corpus_checksum": corpus_checksum,
            "document_count": len(documents),
            "statistics": json.dumps(manifest, ensure_ascii=False),
            "token_count": manifest.get("estimated_token_count", 0),
            "geographic": json.dumps(corpus.get("geographic_provenance", {}), ensure_ascii=False),
            "now": now,
        })
        conn.execute(text(f'''
            INSERT INTO "{name}".analysis_run_corpora(analysis_run_id,corpus_id)
            VALUES (:run_id,:corpus_id)
            ON CONFLICT DO NOTHING
        '''), {"run_id": run_id, "corpus_id": corpus_id})
        for document in documents:
            try:
                metadata = document["metadata"]
                provenance = document["provenance"]
                content = document["content"]
                if not content:
                    raise ValueError("empty document content")
                geographic_names = []
                place = metadata.get("place")
                if isinstance(place, dict) and place.get("name"):
                    geographic_names.append(place["name"])
                geographic_names.extend(
                    road["name"] for road in metadata.get("road_references", [])
                    if isinstance(road, dict) and road.get("name")
                )
                document_type = document["document_type"]
                title = document["title"]
                start_value = metadata.get("historical_start_at")
                end_value = metadata.get("historical_end_at")
                date_value = metadata.get("metrics", {}).get("local_date")
                content_checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()
                provenance = document["provenance"]
                if (
                    provenance.get("driver_identity_snapshot_checksum") != identity_checksum
                    or provenance.get("dataset_revision") != test["dataset_revision"]
                    or provenance.get("raw_observation_checksum") != run["input_observation_checksum"]
                ):
                    raise ApiError(409, "STATE_CONFLICT", "A semantic document has stale provenance.")
                conn.execute(text(f'''
                    INSERT INTO "{name}".semantic_documents
                    (corpus_id,document_id,driver_id,driver_display_name,driver_code,
                     document_type,event_type,title,content,language,started_at,ended_at,
                     local_date,geographic_names,road_references,evidence_quality,
                     content_checksum,source_event_ids,source_trip_ids,source_summary_ids,
                     source_interval_ids,parent_document_ids,metadata,content_tokens)
                    VALUES (:corpus_id,:document_id,:driver_id,:display_name,:driver_code,
                     :document_type,:event_type,:title,:content,:language,
                     CAST(:started_at AS timestamptz),CAST(:ended_at AS timestamptz),
                     CAST(:local_date AS date),CAST(:geographic_names AS jsonb),
                     CAST(:road_references AS jsonb),:evidence_quality,:content_checksum,
                     CAST(:source_event_ids AS jsonb),CAST(:source_trip_ids AS jsonb),
                     CAST(:source_summary_ids AS jsonb),
                     CAST(:source_interval_ids AS jsonb),CAST(:parents AS jsonb),
                     CAST(:metadata AS jsonb),:token_count)
                    ON CONFLICT (corpus_id,document_id) DO NOTHING
                '''), {
                    "corpus_id": corpus_id,
                    "document_id": validate_uuid(document["document_id"]),
                    "driver_id": validate_uuid(document["driver_id"]),
                    "display_name": document.get("driver_display_name"),
                    "driver_code": document.get("driver_code"),
                    "document_type": document_type,
                    "event_type": document.get("event_type"),
                    "title": title,
                    "content": content,
                    "language": document["language"],
                    "started_at": start_value,
                    "ended_at": end_value,
                    "local_date": date_value,
                    "geographic_names": json.dumps(geographic_names, ensure_ascii=False),
                    "road_references": json.dumps(metadata.get("road_references", []), ensure_ascii=False),
                    "evidence_quality": metadata.get("metrics", {}).get("evidence_quality"),
                    "content_checksum": content_checksum,
                    "source_event_ids": json.dumps(provenance.get("source_event_ids", [])),
                    "source_trip_ids": json.dumps(provenance.get("source_trip_ids", [])),
                    "source_summary_ids": json.dumps(provenance.get("source_summary_ids", [])),
                    "source_interval_ids": json.dumps(provenance.get("source_interval_ids", [])),
                    "parents": json.dumps(metadata.get("parent_document_ids", [])),
                    "metadata": json.dumps(metadata, ensure_ascii=False),
                    "token_count": metadata.get("estimated_token_count", 0),
                })
            except (KeyError, TypeError, ValueError) as error:
                raise ApiError(422, "VALIDATION_FAILED", "A semantic document is malformed.") from error

        existing_selection = conn.execute(text(f'''
            SELECT 1 FROM "{name}".active_analysis_selection WHERE singleton=TRUE
        ''')).first()
        if not existing_selection:
            conn.execute(text(f'''
                INSERT INTO "{name}".active_analysis_selection
                (singleton,analysis_run_id,corpus_id,selected_at,selected_by)
                VALUES (TRUE,:run_id,:corpus_id,:now,'first-published')
            '''), {"run_id": run_id, "corpus_id": corpus_id, "now": now})
        result = {
            "analysis_run_id": str(run_id),
            "corpus_id": str(corpus_id),
            "result_checksum": run["result_checksum"],
            "semantic_corpus_checksum": corpus_checksum,
            "event_count": len(events),
            "trip_count": len(trips),
            "summary_count": len(summaries),
            "document_count": len(documents),
        }
        conn.execute(text("""
            UPDATE core.jobs
            SET status='COMPLETED',progress=100,result=CAST(:result AS json),
                finished_at=:now,heartbeat_at=:now
            WHERE id=:job_id
        """), {"result": json.dumps(result), "now": now, "job_id": job_id})
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:job_id"), {"job_id": job_id})
    return result


def finish_analysis_run(
    test_id, job_id, worker_id, lease_token, run_id, status, error_details=None
):
    test_id = validate_uuid(test_id)
    job_id = validate_uuid(job_id)
    run_id = validate_uuid(run_id)
    if status not in ("FAILED", "CANCELLED"):
        raise ApiError(422, "VALIDATION_FAILED", "Analysis runs can only fail or cancel here.")
    now = utcnow()
    with engine.begin() as conn:
        _analysis_worker_row(
            conn, test_id, job_id, worker_id, lease_token,
            allow_cancelling=status == "CANCELLED",
        )
        test_schema = schema_name(test_id)
        run = conn.execute(text(f'''
            UPDATE "{test_schema}".analysis_runs
            SET status=:status,publication_status='REJECTED',
                execution_finished_at=:now,error_details=CAST(:error AS jsonb)
            WHERE analysis_run_id=:run_id AND job_id=:job_id
              AND status IN ('PENDING','RUNNING')
            RETURNING analysis_run_id
        '''), {
            "status": status,
            "now": now,
            "error": json.dumps(error_details or {}, ensure_ascii=False),
            "run_id": run_id,
            "job_id": job_id,
        }).first()
        if not run:
            raise ApiError(409, "STATE_CONFLICT", "Analysis run is no longer active.")
        conn.execute(text("""
            UPDATE core.jobs SET status=:status,finished_at=:now,error_details=CAST(:error AS json)
            WHERE id=:job_id
        """), {
            "status": status,
            "now": now,
            "error": json.dumps(error_details or {}, ensure_ascii=False),
            "job_id": job_id,
        })
        conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:job_id"), {"job_id": job_id})
    return {"analysis_run_id": str(run_id), "status": status}


def activate_analysis_selection(test_id, analysis_run_id, corpus_id):
    test_id = validate_uuid(test_id)
    analysis_run_id = validate_uuid(analysis_run_id)
    corpus_id = validate_uuid(corpus_id)
    now = utcnow()
    with engine.begin() as conn:
        test = conn.execute(text("""
            SELECT schema_name,dataset_revision FROM core.test_environments
            WHERE id=:test_id FOR UPDATE
        """), {"test_id": test_id}).mappings().first()
        if not test:
            raise ApiError(404, "NOT_FOUND", "Test environment was not found.")
        name = schema_name(test_id)
        if test["schema_name"] != name:
            raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", "Test schema metadata is inconsistent.")
        result = conn.execute(text(f'''
            SELECT r.status AS run_status,r.dataset_revision,
                   r.driver_identity_snapshot_checksum,
                   c.status AS corpus_status,c.dataset_revision AS corpus_revision,
                   c.driver_identity_snapshot_checksum AS corpus_identity_checksum
            FROM "{name}".analysis_runs r
            JOIN "{name}".analysis_run_corpora rc
              ON rc.analysis_run_id=r.analysis_run_id
            JOIN "{name}".document_corpora c ON c.corpus_id=rc.corpus_id
            WHERE r.analysis_run_id=:run_id AND c.corpus_id=:corpus_id
        '''), {"run_id": analysis_run_id, "corpus_id": corpus_id}).mappings().first()
        if not result or result["run_status"] != "COMPLETED" or result["corpus_status"] != "PUBLISHED":
            raise ApiError(409, "STATE_CONFLICT", "Only published analysis results can be activated.")
        if (
            result["dataset_revision"] != test["dataset_revision"]
            or result["corpus_revision"] != test["dataset_revision"]
        ):
            raise ApiError(409, "STATE_CONFLICT", "Stale analysis results cannot be activated.")
        if result["corpus_identity_checksum"] != _analysis_identity_checksum(conn, name):
            raise ApiError(409, "STATE_CONFLICT", "A corpus with stale driver identities cannot be activated.")
        conn.execute(text(f'''
            INSERT INTO "{name}".active_analysis_selection
                (singleton,analysis_run_id,corpus_id,selected_at,selected_by)
            VALUES (TRUE,:run_id,:corpus_id,:now,'user')
            ON CONFLICT (singleton) DO UPDATE SET
                analysis_run_id=EXCLUDED.analysis_run_id,
                corpus_id=EXCLUDED.corpus_id,
                selected_at=EXCLUDED.selected_at,
                selected_by=EXCLUDED.selected_by
        '''), {"run_id": analysis_run_id, "corpus_id": corpus_id, "now": now})
    return {
        "analysis_run_id": str(analysis_run_id),
        "corpus_id": str(corpus_id),
        "selected_at": now.isoformat(),
    }
