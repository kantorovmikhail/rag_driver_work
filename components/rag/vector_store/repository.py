from collections.abc import Sequence
from datetime import datetime, timezone
import re
import uuid
from typing import Any

from sqlalchemy import bindparam, create_engine, text

from config import settings
from .models import (
    cache_key,
    normalize_for_pgvector,
    vector_checksum,
)


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=2,
    max_overflow=1,
)
_SCHEMA_RE = re.compile(r"^test_[0-9a-f]{32}$")


def authorized_test_schema(test_id: str) -> str:
    parsed_id = uuid.UUID(test_id)
    schema = f"test_{parsed_id.hex}"
    if not _SCHEMA_RE.fullmatch(schema):
        raise ValueError("Refusing to query an unauthorized test schema.")
    return schema


def database_ready() -> dict[str, Any]:
    with engine.connect() as connection:
        version = connection.execute(text(
            "SELECT extversion FROM pg_extension WHERE extname='vector'"
        )).scalar_one_or_none()
        if version is None:
            raise RuntimeError("The PostgreSQL vector extension is not installed.")
        return {
            "connected": True,
            "vector_extension": version,
            "database_user": connection.execute(text("SELECT current_user")).scalar_one(),
        }


def load_documents(
    test_id: str,
    corpus_id: str,
    *,
    page_size: int = 100,
) -> list[dict[str, Any]]:
    schema = authorized_test_schema(test_id)
    corpus_uuid = uuid.UUID(corpus_id)
    documents: list[dict[str, Any]] = []
    last_id: uuid.UUID | None = None
    with engine.connect() as connection:
        while True:
            if last_id is None:
                statement = text(f'''
                    SELECT document_id,content,content_checksum
                    FROM "{schema}".semantic_documents
                    WHERE corpus_id=:corpus_id
                    ORDER BY document_id
                    LIMIT :limit
                ''')
                params = {"corpus_id": corpus_uuid, "limit": page_size}
            else:
                statement = text(f'''
                    SELECT document_id,content,content_checksum
                    FROM "{schema}".semantic_documents
                    WHERE corpus_id=:corpus_id AND document_id>:last_id
                    ORDER BY document_id
                    LIMIT :limit
                ''')
                params = {
                    "corpus_id": corpus_uuid,
                    "last_id": last_id,
                    "limit": page_size,
                }
            rows = connection.execute(statement, params).mappings().all()
            if not rows:
                break
            documents.extend({
                "document_id": str(row["document_id"]),
                "content": row["content"],
                "content_checksum": row["content_checksum"].strip(),
            } for row in rows)
            last_id = rows[-1]["document_id"]
            if len(rows) < page_size:
                break
    return documents


def _read_vector(value: str) -> tuple[float, ...]:
    if not isinstance(value, str) or not value.startswith("[") or not value.endswith("]"):
        raise ValueError("Stored embedding vector has an invalid representation.")
    body = value[1:-1]
    return tuple(float(item) for item in body.split(",")) if body else ()


def read_index_vectors(
    test_id: str,
    index_id: str,
    document_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    if not document_ids:
        return {}
    schema = authorized_test_schema(test_id)
    statement = text(f'''
        SELECT document_id,document_content_checksum,embedded_text_checksum,
               embedding::text AS vector,vector_dimensions,vector_checksum
        FROM "{schema}".document_embeddings
        WHERE embedding_index_id=:index_id AND document_id IN :document_ids
    ''').bindparams(bindparam("document_ids", expanding=True))
    with engine.connect() as connection:
        rows = connection.execute(statement, {
            "index_id": uuid.UUID(index_id),
            "document_ids": [uuid.UUID(value) for value in document_ids],
        }).mappings().all()
    return {
        str(row["document_id"]): {
            "document_content_checksum": row["document_content_checksum"].strip(),
            "embedded_text_checksum": row["embedded_text_checksum"].strip(),
            "vector": _read_vector(row["vector"]),
            "vector_dimensions": row["vector_dimensions"],
            "vector_checksum": row["vector_checksum"].strip(),
        }
        for row in rows
    }


def read_cached_vectors(
    test_id: str,
    cache_keys: Sequence[str],
) -> dict[str, dict[str, Any]]:
    if not cache_keys:
        return {}
    schema = authorized_test_schema(test_id)
    statement = text(f'''
        SELECT cache_key,provider_id,model_id,model_version,input_checksum,
               configuration_checksum,input_construction_policy,
               input_construction_version,embedding::text AS vector,
               vector_dimensions,vector_checksum
        FROM "{schema}".embedding_vector_cache
        WHERE cache_key IN :cache_keys
    ''').bindparams(bindparam("cache_keys", expanding=True))
    with engine.connect() as connection:
        rows = connection.execute(statement, {"cache_keys": list(cache_keys)}).mappings().all()
    return {
        row["cache_key"].strip(): {
            "provider_id": row["provider_id"],
            "model_id": row["model_id"],
            "model_version": row["model_version"],
            "input_checksum": row["input_checksum"].strip(),
            "configuration_checksum": row["configuration_checksum"].strip(),
            "input_construction_policy": row["input_construction_policy"],
            "input_construction_version": row["input_construction_version"],
            "vector": _read_vector(row["vector"]),
            "vector_dimensions": row["vector_dimensions"],
            "vector_checksum": row["vector_checksum"].strip(),
        }
        for row in rows
    }


def write_batch(
    test_id: str,
    index_id: str,
    corpus_id: str,
    records: Sequence[dict[str, Any]],
    *,
    configuration: dict[str, Any],
    configuration_checksum: str,
) -> None:
    if not records:
        return
    schema = authorized_test_schema(test_id)
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        for record in records:
            vector = normalize_for_pgvector(record["vector"])
            dimensions = len(vector)
            if dimensions != configuration["requested_dimensions"]:
                raise ValueError("Refusing to persist an incompatible vector dimension.")
            if vector_checksum(vector) != record.get("vector_checksum"):
                raise ValueError("Refusing to persist a vector with an invalid checksum.")
            vector_value = "[" + ",".join(repr(value) for value in vector) + "]"
            key = cache_key(
                provider_id=configuration["provider_id"],
                model_id=configuration["model_id"],
                dimensions=dimensions,
                input_checksum=record["embedded_text_checksum"],
                configuration_checksum=configuration_checksum,
                input_policy=configuration["input_construction_policy"],
                input_version=configuration["input_construction_version"],
            )
            connection.execute(text(f'''
                INSERT INTO "{schema}".embedding_vector_cache
                (cache_key,provider_id,model_id,model_version,vector_dimensions,
                 input_checksum,configuration_checksum,input_construction_policy,
                 input_construction_version,embedding,vector_checksum,created_at)
                VALUES (:cache_key,:provider_id,:model_id,NULL,:dimensions,
                 :input_checksum,:configuration_checksum,:input_policy,:input_version,
                 CAST(:vector AS vector),:vector_checksum,:created_at)
                ON CONFLICT (cache_key) DO NOTHING
            '''), {
                "cache_key": key,
                "provider_id": configuration["provider_id"],
                "model_id": configuration["model_id"],
                "dimensions": dimensions,
                "input_checksum": record["embedded_text_checksum"],
                "configuration_checksum": configuration_checksum,
                "input_policy": configuration["input_construction_policy"],
                "input_version": configuration["input_construction_version"],
                "vector": vector_value,
                "vector_checksum": record["vector_checksum"],
                "created_at": now,
            })
            connection.execute(text(f'''
                INSERT INTO "{schema}".document_embeddings
                (embedding_index_id,corpus_id,document_id,document_content_checksum,
                 embedded_text_checksum,embedding,vector_dimensions,vector_checksum,created_at)
                VALUES (:index_id,:corpus_id,:document_id,:content_checksum,
                 :input_checksum,CAST(:vector AS vector),:dimensions,:vector_checksum,:created_at)
                ON CONFLICT (embedding_index_id,document_id) DO UPDATE
                SET document_content_checksum=EXCLUDED.document_content_checksum,
                    embedded_text_checksum=EXCLUDED.embedded_text_checksum,
                    embedding=EXCLUDED.embedding,
                    vector_dimensions=EXCLUDED.vector_dimensions,
                    vector_checksum=EXCLUDED.vector_checksum,
                    created_at=EXCLUDED.created_at
            '''), {
                "index_id": uuid.UUID(index_id),
                "corpus_id": uuid.UUID(corpus_id),
                "document_id": uuid.UUID(record["document_id"]),
                "content_checksum": record["document_content_checksum"],
                "input_checksum": record["embedded_text_checksum"],
                "vector": vector_value,
                "dimensions": dimensions,
                "vector_checksum": record["vector_checksum"],
                "created_at": now,
            })


def list_embedding_runs(
    test_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    schema = authorized_test_schema(test_id)
    with engine.connect() as connection:
        rows = connection.execute(text(f'''
            SELECT embedding_run_id,core_job_id,embedding_index_id,corpus_id,
                   dataset_revision,corpus_checksum,driver_identity_snapshot_checksum,
                   provider_id,model_id,requested_dimensions,actual_dimensions,
                   effective_configuration,configuration_checksum,
                   input_construction_policy,input_construction_version,
                   expected_document_count,processed_document_count,api_request_count,
                   retry_count,token_usage,cache_reuse_count,provider_duration_seconds,
                   status,publication_status,failure_details,created_at,started_at,
                   completed_at,duration_seconds
            FROM "{schema}".embedding_runs
            ORDER BY created_at DESC,embedding_run_id DESC
            LIMIT :limit OFFSET :offset
        '''), {"limit": limit, "offset": offset}).mappings().all()
        total = connection.execute(text(
            f'SELECT COUNT(*) FROM "{schema}".embedding_runs'
        )).scalar_one()
    return [_json_value(dict(row)) for row in rows], total


def get_embedding_run(test_id: str, run_id: str) -> dict[str, Any] | None:
    schema = authorized_test_schema(test_id)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT embedding_run_id,core_job_id,embedding_index_id,corpus_id,
                   dataset_revision,corpus_checksum,driver_identity_snapshot_checksum,
                   provider_id,model_id,requested_dimensions,actual_dimensions,
                   effective_configuration,configuration_checksum,
                   input_construction_policy,input_construction_version,
                   expected_document_count,processed_document_count,api_request_count,
                   retry_count,token_usage,cache_reuse_count,provider_duration_seconds,
                   status,publication_status,failure_details,created_at,started_at,
                   completed_at,duration_seconds
            FROM "{schema}".embedding_runs
            WHERE embedding_run_id=:run_id
        '''), {"run_id": uuid.UUID(run_id)}).mappings().first()
    return _json_value(dict(row)) if row else None


def list_embedding_indexes(test_id: str) -> list[dict[str, Any]]:
    schema = authorized_test_schema(test_id)
    with engine.connect() as connection:
        rows = connection.execute(text(f'''
            SELECT embedding_index_id,identity_checksum,corpus_id,dataset_revision,
                   corpus_checksum,driver_identity_snapshot_checksum,provider_id,model_id,
                   model_version,requested_dimensions,actual_dimensions,
                   effective_configuration,configuration_checksum,
                   input_construction_policy,input_construction_version,distance_metric,
                   expected_document_count,vector_count,status,created_at,ready_at
            FROM "{schema}".embedding_indexes
            ORDER BY created_at DESC,embedding_index_id DESC
        ''')).mappings().all()
    return [_json_value(dict(row)) for row in rows]


def get_embedding_index(test_id: str, index_id: str) -> dict[str, Any] | None:
    schema = authorized_test_schema(test_id)
    with engine.connect() as connection:
        row = connection.execute(text(f'''
            SELECT embedding_index_id,identity_checksum,corpus_id,dataset_revision,
                   corpus_checksum,driver_identity_snapshot_checksum,provider_id,model_id,
                   model_version,requested_dimensions,actual_dimensions,
                   effective_configuration,configuration_checksum,
                   input_construction_policy,input_construction_version,distance_metric,
                   expected_document_count,vector_count,status,created_at,ready_at
            FROM "{schema}".embedding_indexes
            WHERE embedding_index_id=:index_id
        '''), {"index_id": uuid.UUID(index_id)}).mappings().first()
    return _json_value(dict(row)) if row else None


def _retrieval_filter_clause(
    *,
    driver_ids: Sequence[str] | None,
    start_at: datetime | None,
    end_at: datetime | None,
    document_types: Sequence[str] | None,
    evidence_qualities: Sequence[str] | None,
) -> tuple[list[str], dict[str, Any], set[str]]:
    conditions = [
        "de.corpus_id=:corpus_id",
        "sd.corpus_id=:corpus_id",
        "sd.content_checksum=de.document_content_checksum",
        "de.vector_dimensions=:dimensions",
    ]
    parameters: dict[str, Any] = {}
    expanding: set[str] = set()
    if driver_ids:
        conditions.append("sd.driver_id IN :driver_ids")
        parameters["driver_ids"] = [uuid.UUID(item) for item in driver_ids]
        expanding.add("driver_ids")
    if document_types:
        conditions.append("sd.document_type IN :document_types")
        parameters["document_types"] = list(document_types)
        expanding.add("document_types")
    if evidence_qualities:
        conditions.append("sd.evidence_quality IN :evidence_qualities")
        parameters["evidence_qualities"] = list(evidence_qualities)
        expanding.add("evidence_qualities")

    if start_at is not None and end_at is not None:
        conditions.append(
            "("
            "(sd.ended_at IS NOT NULL AND sd.ended_at > sd.started_at "
            "AND sd.started_at < :time_end AND sd.ended_at > :time_start) "
            "OR (sd.started_at IS NOT NULL AND "
            "(sd.ended_at IS NULL OR sd.ended_at=sd.started_at) "
            "AND sd.started_at >= :time_start AND sd.started_at < :time_end)"
            ")"
        )
        parameters.update({"time_start": start_at, "time_end": end_at})
    elif start_at is not None:
        conditions.append(
            "("
            "(sd.ended_at IS NOT NULL AND sd.ended_at > sd.started_at "
            "AND sd.ended_at > :time_start) "
            "OR (sd.started_at IS NOT NULL AND "
            "(sd.ended_at IS NULL OR sd.ended_at=sd.started_at) "
            "AND sd.started_at >= :time_start)"
            ")"
        )
        parameters["time_start"] = start_at
    elif end_at is not None:
        conditions.append("sd.started_at < :time_end")
        parameters["time_end"] = end_at

    return conditions, parameters, expanding


def _retrieval_statement(statement: str, expanding: set[str]):
    query = text(statement)
    if expanding:
        query = query.bindparams(*(
            bindparam(name, expanding=True) for name in sorted(expanding)
        ))
    return query


def count_eligible_documents(
    test_id: str,
    corpus_id: str,
    index_id: str,
    dimensions: int,
    *,
    driver_ids: Sequence[str] | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    document_types: Sequence[str] | None = None,
    evidence_qualities: Sequence[str] | None = None,
) -> int:
    schema = authorized_test_schema(test_id)
    corpus_uuid = uuid.UUID(corpus_id)
    index_uuid = uuid.UUID(index_id)
    conditions, parameters, expanding = _retrieval_filter_clause(
        driver_ids=driver_ids,
        start_at=start_at,
        end_at=end_at,
        document_types=document_types,
        evidence_qualities=evidence_qualities,
    )
    statement = _retrieval_statement(f'''
        SELECT COUNT(*)
        FROM "{schema}".semantic_documents AS sd
        JOIN "{schema}".document_embeddings AS de
          ON de.document_id=sd.document_id
         AND de.corpus_id=sd.corpus_id
         AND de.embedding_index_id=:index_id
        WHERE {' AND '.join(conditions)}
    ''', expanding)
    parameters.update({
        "corpus_id": corpus_uuid,
        "index_id": index_uuid,
        "dimensions": dimensions,
    })
    with engine.connect() as connection:
        result = connection.execute(statement, parameters).scalar_one()
    return int(result)


def search_exact_cosine(
    test_id: str,
    corpus_id: str,
    index_id: str,
    dimensions: int,
    query_vector: Sequence[float],
    *,
    top_k: int,
    driver_ids: Sequence[str] | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    document_types: Sequence[str] | None = None,
    evidence_qualities: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    if not 1 <= top_k <= 100:
        raise ValueError("top_k must be between 1 and 100.")
    if len(query_vector) != dimensions:
        raise ValueError("Query vector dimensions do not match the selected index.")
    schema = authorized_test_schema(test_id)
    corpus_uuid = uuid.UUID(corpus_id)
    index_uuid = uuid.UUID(index_id)
    conditions, parameters, expanding = _retrieval_filter_clause(
        driver_ids=driver_ids,
        start_at=start_at,
        end_at=end_at,
        document_types=document_types,
        evidence_qualities=evidence_qualities,
    )
    vector_literal = "[" + ",".join(repr(float(value)) for value in query_vector) + "]"
    parameters.update({
        "corpus_id": corpus_uuid,
        "index_id": index_uuid,
        "dimensions": dimensions,
        "query_vector": vector_literal,
        "top_k": top_k,
    })
    statement = _retrieval_statement(f'''
        SELECT sd.document_id,sd.document_type,sd.event_type,sd.driver_id,
               sd.driver_display_name,sd.driver_code,sd.title,sd.content,sd.language,
               sd.started_at,sd.ended_at,sd.local_date,sd.geographic_names,
               sd.road_references,sd.evidence_quality,sd.content_checksum,
               sd.source_event_ids,sd.source_trip_ids,sd.source_summary_ids,
               sd.source_interval_ids,sd.parent_document_ids,sd.metadata,
               de.embedding <=> CAST(:query_vector AS vector) AS cosine_distance
        FROM "{schema}".semantic_documents AS sd
        JOIN "{schema}".document_embeddings AS de
          ON de.document_id=sd.document_id
         AND de.corpus_id=sd.corpus_id
         AND de.embedding_index_id=:index_id
        WHERE {' AND '.join(conditions)}
        ORDER BY de.embedding <=> CAST(:query_vector AS vector) ASC,
                 sd.document_id ASC
        LIMIT :top_k
    ''', expanding)
    with engine.connect() as connection:
        rows = connection.execute(statement, parameters).mappings().all()
    return [
        {
            **dict(row),
            "source_references": {
                "source_event_ids": _json_array(row["source_event_ids"]),
                "source_trip_ids": _json_array(row["source_trip_ids"]),
                "source_summary_ids": _json_array(row["source_summary_ids"]),
                "source_interval_ids": _json_array(row["source_interval_ids"]),
            },
            "parent_document_ids": _json_array(row["parent_document_ids"]),
        }
        for row in rows
    ]


def search_exact_cosine_by_group(
    test_id: str,
    corpus_id: str,
    index_id: str,
    dimensions: int,
    query_vector: Sequence[float],
    *,
    per_group_top_k: int,
    group_by_driver: bool,
    group_by_document_type: bool,
    driver_ids: Sequence[str] | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    document_types: Sequence[str] | None = None,
    evidence_qualities: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    if not 1 <= per_group_top_k <= 100:
        raise ValueError("per_group_top_k must be between 1 and 100.")
    if not group_by_driver and not group_by_document_type:
        raise ValueError("At least one result grouping must be enabled.")
    if len(query_vector) != dimensions:
        raise ValueError("Query vector dimensions do not match the selected index.")
    schema = authorized_test_schema(test_id)
    conditions, parameters, expanding = _retrieval_filter_clause(
        driver_ids=driver_ids,
        start_at=start_at,
        end_at=end_at,
        document_types=document_types,
        evidence_qualities=evidence_qualities,
    )
    vector_literal = "[" + ",".join(repr(float(value)) for value in query_vector) + "]"
    parameters.update({
        "corpus_id": uuid.UUID(corpus_id),
        "index_id": uuid.UUID(index_id),
        "dimensions": dimensions,
        "query_vector": vector_literal,
        "per_group_top_k": per_group_top_k,
    })
    partition_columns = [
        column for enabled, column in (
            (group_by_driver, "sd.driver_id"),
            (group_by_document_type, "sd.document_type"),
        )
        if enabled
    ]
    statement = _retrieval_statement(f'''
        WITH ranked_documents AS (
            SELECT sd.document_id,sd.document_type,sd.event_type,sd.driver_id,
                   sd.driver_display_name,sd.driver_code,sd.title,sd.content,sd.language,
                   sd.started_at,sd.ended_at,sd.local_date,sd.geographic_names,
                   sd.road_references,sd.evidence_quality,sd.content_checksum,
                   sd.source_event_ids,sd.source_trip_ids,sd.source_summary_ids,
                   sd.source_interval_ids,sd.parent_document_ids,sd.metadata,
                   de.embedding <=> CAST(:query_vector AS vector) AS cosine_distance,
                   ROW_NUMBER() OVER (
                       PARTITION BY {", ".join(partition_columns)}
                       ORDER BY de.embedding <=> CAST(:query_vector AS vector),
                                sd.document_id
                   ) AS group_rank
            FROM "{schema}".semantic_documents AS sd
            JOIN "{schema}".document_embeddings AS de
              ON de.document_id=sd.document_id
             AND de.corpus_id=sd.corpus_id
             AND de.embedding_index_id=:index_id
            WHERE {' AND '.join(conditions)}
        )
        SELECT * FROM ranked_documents
        WHERE group_rank <= :per_group_top_k
        ORDER BY cosine_distance, driver_id, document_type, document_id
    ''', expanding)
    with engine.connect() as connection:
        rows = connection.execute(statement, parameters).mappings().all()
    return [
        {
            **{
                key: value for key, value in dict(row).items()
                if key != "group_rank"
            },
            "source_references": {
                "source_event_ids": _json_array(row["source_event_ids"]),
                "source_trip_ids": _json_array(row["source_trip_ids"]),
                "source_summary_ids": _json_array(row["source_summary_ids"]),
                "source_interval_ids": _json_array(row["source_interval_ids"]),
            },
            "parent_document_ids": _json_array(row["parent_document_ids"]),
        }
        for row in rows
    ]


def _json_array(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if hasattr(value, "strip") and value.__class__.__name__ == "str":
        return value.strip()
    return value
