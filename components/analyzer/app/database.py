from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import create_engine, text

from .config import settings


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=2,
    max_overflow=1,
)

_SCHEMA_RE = re.compile(r"^test_[0-9a-f]{32}$")


def authorized_test_schema(test_id: str, core_test: dict[str, Any]) -> str:
    parsed_id = uuid.UUID(test_id)
    expected = f"test_{parsed_id.hex}"
    schema = core_test.get("schema_name")
    if schema != expected or not _SCHEMA_RE.fullmatch(schema):
        raise ValueError("Core returned an inconsistent test schema name.")
    return schema


def database_ready() -> bool:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1")).scalar_one()
    return True


def load_raw_observations(schema: str) -> list[dict[str, Any]]:
    if not _SCHEMA_RE.fullmatch(schema):
        raise ValueError("Refusing to query an unauthorized test schema.")
    records: list[dict[str, Any]] = []
    with engine.connect().execution_options(
        isolation_level="REPEATABLE READ",
        stream_results=True,
    ) as connection, connection.begin():
        result = connection.execute(text(f'''
            SELECT driver_id,recorded_at,latitude,longitude
            FROM "{schema}".location_history
            ORDER BY driver_id,recorded_at
        ''')).yield_per(5000)
        for row in result:
            records.append({
                "driver_id": row.driver_id,
                "recorded_at": row.recorded_at,
                "latitude": row.latitude,
                "longitude": row.longitude,
            })
    return records


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value) if isinstance(value, uuid.UUID) else float(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _row_dict(row: Any) -> dict[str, Any]:
    return _json_value(dict(row._mapping))


def _authorized_schema(test_id: str, core: Any) -> tuple[str, dict[str, Any]]:
    test = core.get_test(test_id)
    schema = authorized_test_schema(test_id, test)
    return schema, test


def _pagination(page: int, page_size: int) -> tuple[int, int]:
    size = min(max(page_size, 1), 100)
    number = max(page, 1)
    return number, (number - 1) * size


def _paged_query(
    schema: str,
    table: str,
    where_sql: str,
    params: dict[str, Any],
    page: int,
    page_size: int,
    order_by: str,
) -> dict[str, Any]:
    if not _SCHEMA_RE.fullmatch(schema):
        raise ValueError("Refusing to query an unauthorized test schema.")
    page, offset = _pagination(page, page_size)
    limit = min(max(page_size, 1), 100)
    with engine.connect() as connection:
        total = connection.execute(text(
            f'SELECT COUNT(*) FROM "{schema}".{table} WHERE {where_sql}'
        ), params).scalar_one()
        rows = connection.execute(text(
            f'SELECT * FROM "{schema}".{table} WHERE {where_sql} '
            f'ORDER BY {order_by} LIMIT :limit OFFSET :offset'
        ), {**params, "limit": limit, "offset": offset}).all()
    return {
        "items": [_row_dict(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": limit,
        "pages": max(1, (total + limit - 1) // limit),
    }


def get_analysis_run(test_id: str, run_id: str, core: Any) -> dict[str, Any] | None:
    schema, _ = _authorized_schema(test_id, core)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT * FROM "{schema}".analysis_runs WHERE analysis_run_id=:run_id
        '''), {"run_id": uuid.UUID(run_id)}).first()
    return _row_dict(row) if row else None


def list_analysis_runs(test_id: str, core: Any, page: int, page_size: int) -> dict[str, Any]:
    schema, _ = _authorized_schema(test_id, core)
    return _paged_query(
        schema, "analysis_runs", "TRUE", {}, page, page_size,
        "created_at DESC,analysis_run_id DESC",
    )


def get_run_events(
    test_id: str, run_id: str, core: Any, *, page: int, page_size: int,
    driver_id: str | None = None, event_type: str | None = None,
    start_at: datetime | None = None, end_at: datetime | None = None,
    evidence_quality: str | None = None,
) -> dict[str, Any]:
    schema, _ = _authorized_schema(test_id, core)
    clauses = ["analysis_run_id=:run_id"]
    params: dict[str, Any] = {"run_id": uuid.UUID(run_id)}
    for column, value, key in (
        ("driver_id", driver_id, "driver_id"),
        ("event_type", event_type, "event_type"),
        ("evidence_quality", evidence_quality, "evidence_quality"),
    ):
        if value is not None:
            clauses.append(f"{column}=:{key}")
            params[key] = uuid.UUID(value) if key == "driver_id" else value
    if start_at is not None:
        clauses.append("ended_at >= :start_at")
        params["start_at"] = start_at
    if end_at is not None:
        clauses.append("started_at <= :end_at")
        params["end_at"] = end_at
    return _paged_query(
        schema, "analyzed_events", " AND ".join(clauses), params,
        page, page_size, "started_at,event_id",
    )


def get_run_trips(
    test_id: str, run_id: str, core: Any, *, page: int, page_size: int,
    driver_id: str | None = None, start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> dict[str, Any]:
    schema, _ = _authorized_schema(test_id, core)
    clauses = ["analysis_run_id=:run_id"]
    params: dict[str, Any] = {"run_id": uuid.UUID(run_id)}
    if driver_id:
        clauses.append("driver_id=:driver_id")
        params["driver_id"] = uuid.UUID(driver_id)
    if start_at:
        clauses.append("ended_at >= :start_at")
        params["start_at"] = start_at
    if end_at:
        clauses.append("started_at <= :end_at")
        params["end_at"] = end_at
    return _paged_query(
        schema, "analyzed_trips", " AND ".join(clauses), params,
        page, page_size, "started_at,trip_id",
    )


def get_run_summaries(
    test_id: str, run_id: str, core: Any, *, page: int, page_size: int,
    driver_id: str | None = None, summary_type: str | None = None,
    local_date: date | None = None,
) -> dict[str, Any]:
    schema, _ = _authorized_schema(test_id, core)
    clauses = ["analysis_run_id=:run_id"]
    params: dict[str, Any] = {"run_id": uuid.UUID(run_id)}
    if driver_id:
        clauses.append("driver_id=:driver_id")
        params["driver_id"] = uuid.UUID(driver_id)
    if summary_type:
        clauses.append("summary_type=:summary_type")
        params["summary_type"] = summary_type
    if local_date:
        clauses.append("local_date=:local_date")
        params["local_date"] = local_date
    return _paged_query(
        schema, "analysis_summaries", " AND ".join(clauses), params,
        page, page_size, "local_date,summary_id",
    )


def get_run_corpora(test_id: str, run_id: str, core: Any) -> list[dict[str, Any]]:
    schema, _ = _authorized_schema(test_id, core)
    with engine.connect() as connection:
        rows = connection.execute(text(f'''
            SELECT c.* FROM "{schema}".document_corpora c
            JOIN "{schema}".analysis_run_corpora rc USING (corpus_id)
            WHERE rc.analysis_run_id=:run_id
            ORDER BY c.created_at,c.corpus_id
        '''), {"run_id": uuid.UUID(run_id)}).all()
    return [_row_dict(row) for row in rows]


def get_corpus(
    test_id: str, corpus_id: str, core: Any,
) -> dict[str, Any] | None:
    schema, _ = _authorized_schema(test_id, core)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT * FROM "{schema}".document_corpora WHERE corpus_id=:corpus_id
        '''), {"corpus_id": uuid.UUID(corpus_id)}).first()
    return _row_dict(row) if row else None


def list_documents(
    test_id: str, corpus_id: str, core: Any, *, page: int, page_size: int,
    driver_id: str | None = None, document_type: str | None = None,
    event_type: str | None = None, start_at: datetime | None = None,
    end_at: datetime | None = None, local_date: date | None = None,
    evidence_quality: str | None = None, geographic_place: str | None = None,
) -> dict[str, Any]:
    schema, _ = _authorized_schema(test_id, core)
    clauses = ["corpus_id=:corpus_id"]
    params: dict[str, Any] = {"corpus_id": uuid.UUID(corpus_id)}
    filters = (
        ("driver_id", driver_id, "driver_id", uuid.UUID),
        ("document_type", document_type, "document_type", str),
        ("event_type", event_type, "event_type", str),
        ("evidence_quality", evidence_quality, "evidence_quality", str),
    )
    for column, value, key, cast in filters:
        if value is not None:
            clauses.append(f"{column}=:{key}")
            params[key] = cast(value)
    if start_at:
        clauses.append("(ended_at IS NULL OR ended_at >= :start_at)")
        params["start_at"] = start_at
    if end_at:
        clauses.append("(started_at IS NULL OR started_at <= :end_at)")
        params["end_at"] = end_at
    if local_date:
        clauses.append("local_date=:local_date")
        params["local_date"] = local_date
    if geographic_place:
        clauses.append("geographic_names @> CAST(:geographic_place AS jsonb)")
        params["geographic_place"] = json.dumps([geographic_place], ensure_ascii=False)
    return _paged_query(
        schema, "semantic_documents", " AND ".join(clauses), params,
        page, page_size, "started_at NULLS FIRST,document_id",
    )


def get_document(
    test_id: str, corpus_id: str, document_id: str, core: Any,
) -> dict[str, Any] | None:
    schema, _ = _authorized_schema(test_id, core)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT * FROM "{schema}".semantic_documents
            WHERE corpus_id=:corpus_id AND document_id=:document_id
        '''), {
            "corpus_id": uuid.UUID(corpus_id),
            "document_id": uuid.UUID(document_id),
        }).first()
    return _row_dict(row) if row else None


def get_active_selection(test_id: str, core: Any) -> dict[str, Any] | None:
    schema, _ = _authorized_schema(test_id, core)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT s.analysis_run_id,s.corpus_id,s.selected_at,s.selected_by,
                   r.dataset_revision,r.driver_identity_snapshot_checksum,
                   r.status AS run_status,r.result_statistics,r.result_checksum,
                   c.dataset_revision AS corpus_revision,
                   c.driver_identity_snapshot_checksum AS corpus_identity_checksum,
                   c.corpus_checksum,c.document_count,c.estimated_token_count,
                   c.chunking_strategy_id,c.chunking_strategy_version,c.status AS corpus_status
            FROM "{schema}".active_analysis_selection s
            JOIN "{schema}".analysis_runs r USING (analysis_run_id)
            JOIN "{schema}".document_corpora c USING (corpus_id)
            WHERE s.singleton=TRUE
        ''')).mappings().first()
    return _json_value(dict(row)) if row else None
