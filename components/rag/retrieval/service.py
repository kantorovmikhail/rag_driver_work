from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
import time
from typing import Any, Callable
from uuid import UUID, uuid4

import tiktoken
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.clients import ServiceRequestError
from config import settings
from embeddings.configuration import EmbeddingConfiguration
from embeddings.models import EmbeddingProviderError
from embeddings.openai_provider import OpenAIEmbeddingProvider
from vector_store import repository
from vector_store.models import canonical_checksum, normalize_for_pgvector

from .query_understanding import (
    QUERY_UNDERSTANDING_VERSION,
    RESOLVER_VERSION,
    TEMPORAL_RESOLVER_VERSION,
    QueryUnderstandingError,
    classify_query_intent,
    resolve_document_types,
    resolve_drivers,
    resolve_evidence_qualities,
    resolve_temporal_filter,
)


logger = logging.getLogger(__name__)
RETRIEVAL_STRATEGY_ID = "exact-cosine"
RETRIEVAL_STRATEGY_VERSION = "1.0.0"
SUPPORTED_INPUT_POLICY = "content-only"
SUPPORTED_INPUT_VERSION = "1.0.0"
MAX_QUERY_CHARACTERS = 4000
MAX_QUERY_TOKENS = 8191


class RetrievalError(RuntimeError):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.details = details
        super().__init__(message)


def _clarification(error: QueryUnderstandingError) -> RetrievalError:
    status_code = 409 if error.code in {
        "DRIVER_NOT_FOUND",
        "DRIVER_FILTER_CONFLICT",
        "DOCUMENT_TYPE_FILTER_CONFLICT",
        "UNSUPPORTED_TEMPORAL_EXPRESSION",
    } else 422
    details = dict(error.details)
    if error.code in {"DRIVER_NOT_FOUND", "UNSUPPORTED_TEMPORAL_EXPRESSION"}:
        details["outcome"] = "CLARIFICATION_REQUIRED"
    if error.code == "DRIVER_FILTER_CONFLICT":
        details["outcome"] = "CLARIFICATION_REQUIRED"
    return RetrievalError(status_code, error.code, str(error), details)


def _require_test(test_id: str, core: Any) -> dict[str, Any]:
    try:
        test = core.get_test(test_id)
    except ServiceRequestError as error:
        raise RetrievalError(error.status_code, error.code, error.safe_message) from error
    if test.get("status") != "READY":
        raise RetrievalError(
            409,
            "TEST_NOT_READY",
            "The selected test environment is not ready.",
        )
    return test


def _get_corpus(test_id: str, corpus_id: str, analyzer: Any) -> dict[str, Any]:
    try:
        corpus = analyzer.find_corpus(test_id, corpus_id)
    except ServiceRequestError as error:
        raise RetrievalError(error.status_code, error.code, error.safe_message) from error
    if corpus is None:
        raise RetrievalError(404, "CORPUS_NOT_FOUND", "Published Analyzer corpus was not found.")
    if corpus.get("status") != "PUBLISHED":
        raise RetrievalError(409, "CORPUS_NOT_PUBLISHED", "The selected Analyzer corpus is not published.")
    if corpus.get("corpus_valid") is not True:
        raise RetrievalError(
            409,
            "CORPUS_STALE",
            "The selected Analyzer corpus is stale and cannot be searched.",
            {"reasons": corpus.get("corpus_stale_reasons", [])},
        )
    corpus_revision = corpus.get("dataset_revision")
    if isinstance(corpus_revision, bool) or not isinstance(corpus_revision, int) or corpus_revision < 0:
        raise RetrievalError(409, "CORPUS_PROVENANCE_INVALID", "The corpus revision is unavailable.")
    return corpus


def _validate_index(
    index: dict[str, Any] | None,
    test: dict[str, Any],
    corpus: dict[str, Any],
    corpus_id: str,
) -> dict[str, Any]:
    if index is None:
        raise RetrievalError(404, "INDEX_NOT_FOUND", "Embedding index was not found.")
    if index.get("status") != "READY":
        raise RetrievalError(
            409,
            "INDEX_NOT_READY",
            "The selected embedding index is not READY.",
            {"status": index.get("status")},
        )
    dataset_revision = test.get("dataset_revision")
    if (
        index.get("corpus_id") != corpus_id
        or corpus.get("corpus_id") != corpus_id
    ):
        raise RetrievalError(
            409,
            "INDEX_CORPUS_MISMATCH",
            "The embedding index does not belong to the explicitly selected corpus.",
        )
    if (
        index.get("dataset_revision") != dataset_revision
        or corpus.get("dataset_revision") != dataset_revision
        or index.get("corpus_checksum") != corpus.get("corpus_checksum")
        or index.get("driver_identity_snapshot_checksum")
        != corpus.get("driver_identity_snapshot_checksum")
    ):
        raise RetrievalError(
            409,
            "INDEX_STALE",
            "The selected embedding index is stale or incompatible with the current corpus.",
        )
    if (
        index.get("distance_metric") != "cosine"
        or index.get("provider_id") != "openai"
        or not isinstance(index.get("model_id"), str)
        or not isinstance(index.get("actual_dimensions"), int)
        or index.get("actual_dimensions") != index.get("requested_dimensions")
        or index.get("vector_count") != index.get("expected_document_count")
        or index.get("expected_document_count") != corpus.get("document_count")
    ):
        raise RetrievalError(
            409,
            "INDEX_CONFIGURATION_INCOMPATIBLE",
            "The selected index has unsupported provider, metric, dimensions, or vector counts.",
        )
    effective = index.get("effective_configuration")
    if (
        not isinstance(effective, dict)
        or effective.get("input_construction_policy") != SUPPORTED_INPUT_POLICY
        or effective.get("input_construction_version") != SUPPORTED_INPUT_VERSION
        or effective.get("provider_id") != index.get("provider_id")
        or effective.get("model_id") != index.get("model_id")
        or effective.get("requested_dimensions") != index.get("requested_dimensions")
        or effective.get("api_base_url") != settings.openai_base_url.rstrip("/")
    ):
        raise RetrievalError(
            409,
            "INDEX_CONFIGURATION_INCOMPATIBLE",
            "The selected index input or embedding configuration is unsupported.",
        )
    return index


def _query_configuration(index: dict[str, Any]) -> EmbeddingConfiguration:
    values = EmbeddingConfiguration.from_settings().model_dump()
    values.update({
        "provider_id": index["provider_id"],
        "model_id": index["model_id"],
        "requested_dimensions": index["actual_dimensions"],
    })
    try:
        return EmbeddingConfiguration.model_validate(values)
    except ValidationError as error:
        raise RetrievalError(
            409,
            "INDEX_CONFIGURATION_INCOMPATIBLE",
            "The server cannot create query embeddings for this index configuration.",
        ) from error


def _query_token_count(query: str) -> int:
    try:
        count = len(tiktoken.get_encoding("cl100k_base").encode(query))
    except (ValueError, RuntimeError) as error:
        raise RetrievalError(
            503,
            "TOKENIZER_UNAVAILABLE",
            "The local query tokenizer is temporarily unavailable.",
        ) from error
    if count > MAX_QUERY_TOKENS:
        raise RetrievalError(
            422,
            "QUERY_TOKEN_LIMIT_EXCEEDED",
            "The query exceeds the maximum local token limit.",
            {"maximum_tokens": MAX_QUERY_TOKENS, "query_tokens": count},
        )
    return count


def _serialize_document(row: dict[str, Any], driver: dict[str, Any] | None) -> dict[str, Any]:
    metadata = row.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    source = row.get("source_references")
    source = source if isinstance(source, dict) else {}
    driver = driver or {}
    distance = float(row["cosine_distance"])
    return {
        "rank": row["rank"],
        "document_id": str(row["document_id"]),
        "document_type": row["document_type"],
        "event_type": row.get("event_type"),
        "driver_id": str(row["driver_id"]),
        "driver_code": driver.get("driver_code") or row.get("driver_code"),
        "driver_first_name": driver.get("first_name"),
        "driver_last_name": driver.get("last_name"),
        "driver_display_name": driver.get("display_name") or row.get("driver_display_name"),
        "title": row["title"],
        "content": row["content"],
        "language": row.get("language"),
        "started_at": _iso_value(row.get("started_at")),
        "ended_at": _iso_value(row.get("ended_at")),
        "local_date": _iso_value(row.get("local_date")),
        "geographic_names": row.get("geographic_names") or [],
        "road_references": row.get("road_references") or [],
        "geographic_metadata": metadata.get("place"),
        "evidence_quality": row.get("evidence_quality"),
        "evidence_limitations": metadata.get("evidence_limitations") or [],
        "cosine_distance": distance,
        "cosine_similarity": 1.0 - distance,
        "content_checksum": row["content_checksum"],
        "source_references": source,
        "parent_document_ids": [
            str(item) for item in row.get("parent_document_ids", [])
        ],
        "metadata": metadata,
    }


def _round_robin_group_limit(
    rows: list[dict[str, Any]],
    top_k: int,
    *,
    group_by_driver: bool,
    group_by_document_type: bool,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        key = tuple(
            str(row.get(field) or "")
            for enabled, field in (
                (group_by_driver, "driver_id"),
                (group_by_document_type, "document_type"),
            )
            if enabled
        )
        groups.setdefault(key, []).append(row)
    selected: list[dict[str, Any]] = []
    while len(selected) < top_k and any(groups.values()):
        for key in sorted(groups):
            if groups[key] and len(selected) < top_k:
                selected.append(groups[key].pop(0))
    return selected


def _iso_value(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def search_retrieval(
    test_id: str,
    payload: dict[str, Any],
    *,
    core: Any,
    analyzer: Any,
    provider_factory: Callable[[EmbeddingConfiguration], Any] = OpenAIEmbeddingProvider,
    credential_available: bool | None = None,
    skip_vector_search: bool = False,
    per_driver_top_k: bool = False,
) -> dict[str, Any]:
    if not isinstance(payload.get("query"), str) or not payload["query"].strip():
        raise RetrievalError(422, "EMPTY_QUERY", "Query text must not be empty.")
    query = payload["query"]
    if len(query) > MAX_QUERY_CHARACTERS:
        raise RetrievalError(
            422,
            "QUERY_LENGTH_EXCEEDED",
            "Query text exceeds the maximum character length.",
            {"maximum_characters": MAX_QUERY_CHARACTERS},
        )
    try:
        canonical_test_id = str(UUID(test_id))
        corpus_id = str(UUID(str(payload["corpus_id"])))
        index_id = str(UUID(str(payload["embedding_index_id"])))
    except (KeyError, ValueError, TypeError) as error:
        raise RetrievalError(422, "INVALID_SELECTION", "Test, corpus, and index IDs are required UUIDs.") from error

    request_id = str(uuid4())
    total_started = time.perf_counter()
    initial_dataset_resolution_started = time.perf_counter()
    request_validation_ms = (time.perf_counter() - total_started) * 1000
    validation_started = time.perf_counter()
    request_validation_ms = 0.0
    retrieval_http_ms = 0.0
    dataset_started = time.perf_counter()
    test = _require_test(canonical_test_id, core)
    retrieval_http_ms += (time.perf_counter() - dataset_started) * 1000
    corpus_started = time.perf_counter()
    corpus = _get_corpus(canonical_test_id, corpus_id, analyzer)
    retrieval_http_ms += (time.perf_counter() - corpus_started) * 1000
    try:
        initial_index = repository.get_embedding_index(canonical_test_id, index_id)
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not read retrieval index; error_type=%s", type(error).__name__)
        raise RetrievalError(503, "DATABASE_UNAVAILABLE", "Embedding index is temporarily unavailable.") from error
    index = _validate_index(initial_index, test, corpus, corpus_id)

    try:
        directory_started = time.perf_counter()
        directory = core.get_drivers(canonical_test_id)
        retrieval_http_ms += (time.perf_counter() - directory_started) * 1000
    except ServiceRequestError as error:
        raise RetrievalError(error.status_code, error.code, error.safe_message) from error
    if (
        directory.get("test_id") != canonical_test_id
        or directory.get("dataset_revision") != test.get("dataset_revision")
        or not isinstance(directory.get("drivers"), list)
    ):
        raise RetrievalError(
            409,
            "DRIVER_DIRECTORY_STALE",
            "The Core driver directory does not match the selected dataset revision.",
        )
    drivers = directory["drivers"]
    dataset_resolution_ms = (
        time.perf_counter() - initial_dataset_resolution_started
    ) * 1000
    query_preparation_started = time.perf_counter()

    query_mode = payload.get("query_mode", "semantic")
    if query_mode not in {"semantic", "advanced"}:
        raise RetrievalError(422, "INVALID_QUERY_MODE", "Choose a supported query mode.")
    advanced = query_mode == "advanced"
    try:
        resolved_driver_ids, driver_resolution = resolve_drivers(
            query, drivers, payload.get("driver_ids")
        )
        document_types, type_diagnostics = resolve_document_types(
            query if advanced else "", payload.get("document_types")
        )
        evidence_qualities = resolve_evidence_qualities(payload.get("evidence_qualities"))
        reference_timestamp = payload.get("reference_timestamp") or datetime.now(timezone.utc)
        temporal = resolve_temporal_filter(
            query if advanced else "",
            structured_start=(payload.get("time_range") or {}).get("start_at"),
            structured_end=(payload.get("time_range") or {}).get("end_at"),
            reference_timestamp=reference_timestamp,
        )
    except QueryUnderstandingError as error:
        raise _clarification(error) from error

    if driver_resolution["status"] in {"AMBIGUOUS", "NOT_FOUND"}:
        raise RetrievalError(
            409,
            "CLARIFICATION_REQUIRED",
            "The driver reference could not be resolved. Check the name or code, or select a driver in the filters.",
            {
                "outcome": "CLARIFICATION_REQUIRED",
                "driver_resolution": driver_resolution,
            },
        )

    top_k = payload.get("top_k", 10)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 100:
        raise RetrievalError(422, "INVALID_TOP_K", "top_k must be between 1 and 100.")
    intent = {**classify_query_intent(query), "interpretation_applied": advanced}
    effective_filters = {
        "driver_ids": resolved_driver_ids or [],
        "time_range": {
            "start_at": temporal.start_at.isoformat() if temporal.start_at else None,
            "end_at": temporal.end_at.isoformat() if temporal.end_at else None,
        },
        "document_types": document_types or [],
        "evidence_qualities": evidence_qualities or [],
    }
    retrieval_configuration = {
        "strategy_id": RETRIEVAL_STRATEGY_ID,
        "strategy_version": RETRIEVAL_STRATEGY_VERSION,
        "query_mode": query_mode,
        "query_understanding_version": QUERY_UNDERSTANDING_VERSION,
        "driver_resolver_version": RESOLVER_VERSION,
        "temporal_resolver_version": TEMPORAL_RESOLVER_VERSION,
        "timezone": temporal.diagnostics["timezone"],
        "top_k": top_k,
        "max_query_characters": MAX_QUERY_CHARACTERS,
        "max_query_tokens": MAX_QUERY_TOKENS,
        "distance_metric": "cosine",
        "input_construction_policy": index["effective_configuration"]["input_construction_policy"],
        "input_construction_version": index["effective_configuration"]["input_construction_version"],
        "similarity_threshold": None,
    }
    try:
        configuration_checksum = canonical_checksum(retrieval_configuration)
        eligible_count = repository.count_eligible_documents(
            canonical_test_id,
            corpus_id,
            index_id,
            index["actual_dimensions"],
            driver_ids=resolved_driver_ids,
            start_at=temporal.start_at,
            end_at=temporal.end_at,
            document_types=document_types,
            evidence_qualities=evidence_qualities,
        )
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not count retrieval candidates; error_type=%s", type(error).__name__)
        raise RetrievalError(503, "DATABASE_UNAVAILABLE", "Retrieval candidates are temporarily unavailable.") from error

    query_tokens = _query_token_count(query)
    query_preparation_ms = (time.perf_counter() - query_preparation_started) * 1000
    embedding_result = None
    provider_request_count = 0
    provider_retry_count = 0
    provider_tokens = None
    embedding_elapsed_ms = 0.0
    provider_config = _query_configuration(index)

    if eligible_count and not skip_vector_search:
        credentials_configured = (
            settings.credentials_configured
            if credential_available is None
            else credential_available
        )
        if not credentials_configured:
            raise RetrievalError(
                503,
                "CREDENTIALS_NOT_CONFIGURED",
                "OPENAI_API_KEY is not configured in the RAG server environment.",
            )
        try:
            provider = provider_factory(provider_config)
            embedding_started = time.perf_counter()
            batch = provider.embed_documents([query])
            embedding_elapsed_ms = (time.perf_counter() - embedding_started) * 1000
        except EmbeddingProviderError as error:
            status = 503 if error.code == "CREDENTIALS_NOT_CONFIGURED" else 502
            raise RetrievalError(status, error.code, error.safe_message) from error
        if (
            batch.provider_id != index["provider_id"]
            or batch.model_id != index["model_id"]
            or batch.dimensions != index["actual_dimensions"]
            or len(batch.results) != 1
        ):
            raise RetrievalError(
                502,
                "INVALID_QUERY_EMBEDDING",
                "The provider returned an embedding incompatible with the selected index.",
            )
        embedding_result = batch.results[0]
        vector = embedding_result.vector
        if (
            embedding_result.provider_id != index["provider_id"]
            or embedding_result.model_id != index["model_id"]
            or embedding_result.dimensions != index["actual_dimensions"]
            or len(vector) != index["actual_dimensions"]
            or not all(math.isfinite(value) for value in vector)
            or not any(value != 0 for value in vector)
        ):
            raise RetrievalError(
                502,
                "INVALID_QUERY_EMBEDDING",
                "The provider returned an invalid query vector.",
            )
        try:
            vector = normalize_for_pgvector(vector)
        except ValueError as error:
            raise RetrievalError(
                502,
                "INVALID_QUERY_EMBEDDING",
                "The query vector cannot be represented safely by pgvector.",
            ) from error
        provider_retry_count = batch.retry_count
        provider_request_count = batch.request_count + batch.retry_count
        provider_tokens = batch.provider_tokens

    search_started = time.perf_counter()
    try:
        group_by_driver = bool(resolved_driver_ids and len(resolved_driver_ids) > 1)
        group_by_document_type = bool(document_types and len(document_types) > 1)
        if (
            embedding_result is not None
            and per_driver_top_k
            and (group_by_driver or group_by_document_type)
        ):
            per_driver_limit = min(top_k, 3)
            rows = repository.search_exact_cosine_by_group(
                canonical_test_id,
                corpus_id,
                index_id,
                index["actual_dimensions"],
                vector,
                per_group_top_k=per_driver_limit,
                group_by_driver=group_by_driver,
                group_by_document_type=group_by_document_type,
                driver_ids=resolved_driver_ids,
                start_at=temporal.start_at,
                end_at=temporal.end_at,
                document_types=document_types,
                evidence_qualities=evidence_qualities,
            )
            rows = _round_robin_group_limit(
                rows,
                top_k,
                group_by_driver=group_by_driver,
                group_by_document_type=group_by_document_type,
            )
        else:
            rows = (
                repository.search_exact_cosine(
                canonical_test_id,
                corpus_id,
                index_id,
                index["actual_dimensions"],
                vector,
                top_k=top_k,
                driver_ids=resolved_driver_ids,
                start_at=temporal.start_at,
                end_at=temporal.end_at,
                document_types=document_types,
                evidence_qualities=evidence_qualities,
            )
            if embedding_result is not None
            else []
            )
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Exact cosine retrieval failed; error_type=%s", type(error).__name__)
        raise RetrievalError(503, "DATABASE_UNAVAILABLE", "Vector retrieval is temporarily unavailable.") from error
    search_elapsed_ms = (time.perf_counter() - search_started) * 1000

    # External embedding is deliberately outside DB transactions; freshness is rechecked before results escape.
    freshness_started = time.perf_counter()
    final_test_started = time.perf_counter()
    final_test = _require_test(canonical_test_id, core)
    retrieval_http_ms += (time.perf_counter() - final_test_started) * 1000
    final_corpus_started = time.perf_counter()
    final_corpus = _get_corpus(canonical_test_id, corpus_id, analyzer)
    retrieval_http_ms += (time.perf_counter() - final_corpus_started) * 1000
    try:
        final_index = repository.get_embedding_index(canonical_test_id, index_id)
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not revalidate retrieval index; error_type=%s", type(error).__name__)
        raise RetrievalError(503, "DATABASE_UNAVAILABLE", "Retrieval freshness is temporarily unavailable.") from error
    _validate_index(final_index, final_test, final_corpus, corpus_id)
    if (
        final_test.get("dataset_revision") != test.get("dataset_revision")
        or final_corpus.get("corpus_checksum") != corpus.get("corpus_checksum")
        or final_corpus.get("driver_identity_snapshot_checksum")
        != corpus.get("driver_identity_snapshot_checksum")
    ):
        raise RetrievalError(
            409,
            "SOURCE_CHANGED_DURING_RETRIEVAL",
            "The dataset, driver identity, or corpus changed while retrieval was in progress.",
        )
    freshness_revalidation_ms = (time.perf_counter() - freshness_started) * 1000
    document_loading_started = time.perf_counter()
    driver_by_id = {
        str(UUID(str(item["driver_id"]))): item for item in drivers
    }
    ranked = [
        _serialize_document(
            {**row, "rank": rank},
            driver_by_id.get(str(row["driver_id"])),
        )
        for rank, row in enumerate(rows, start=1)
    ]
    document_loading_ms = (time.perf_counter() - document_loading_started) * 1000
    total_elapsed_ms = (time.perf_counter() - total_started) * 1000
    return {
        "request_id": request_id,
        "outcome": "COMPLETED",
        "query": query,
        "test_id": canonical_test_id,
        "dataset_revision": test.get("dataset_revision"),
        "corpus": {
            "corpus_id": corpus_id,
            "corpus_checksum": corpus.get("corpus_checksum"),
            "driver_identity_snapshot_checksum": corpus.get("driver_identity_snapshot_checksum"),
        },
        "embedding_index": {
            "embedding_index_id": index_id,
            "provider_id": index["provider_id"],
            "model_id": index["model_id"],
            "dimensions": index["actual_dimensions"],
            "configuration_checksum": index["configuration_checksum"],
            "distance_metric": index["distance_metric"],
        },
        "retrieval_configuration": {
            **retrieval_configuration,
            "configuration_checksum": configuration_checksum,
        },
        "diagnostics": {
            "driver_resolution": driver_resolution,
            "document_type_interpretation": type_diagnostics,
            "temporal_interpretation": temporal.diagnostics,
            "effective_filters": effective_filters,
            "query_token_count": query_tokens,
            "eligible_document_count": eligible_count,
            "returned_document_count": len(ranked),
            "timing_ms": {
                "request_validation": round(request_validation_ms, 3),
                "dataset_index_resolution": round(dataset_resolution_ms, 3),
                "query_preparation": round(query_preparation_ms, 3),
                "query_embedding": round(embedding_elapsed_ms, 3),
                "database_search": round(search_elapsed_ms, 3),
                "retrieval_http_requests": round(retrieval_http_ms, 3),
                "document_loading": round(document_loading_ms, 3),
                "freshness_revalidation": round(freshness_revalidation_ms, 3),
                "total": round(total_elapsed_ms, 3),
            },
            "provider_usage": {
                "provider_id": index["provider_id"],
                "request_count_including_retries": provider_request_count,
                "retry_count": provider_retry_count,
                "reported_tokens": provider_tokens,
            },
            "query_intent": intent,
            "per_driver_retrieval": (
                {
                    "enabled": per_driver_top_k and bool(resolved_driver_ids and len(resolved_driver_ids) > 1),
                    "per_driver_limit": min(top_k, 3) if per_driver_top_k and resolved_driver_ids and len(resolved_driver_ids) > 1 else None,
                    "driver_ids": resolved_driver_ids or [],
                }
            ),
            "per_group_retrieval": {
                "enabled": per_driver_top_k and (
                    bool(resolved_driver_ids and len(resolved_driver_ids) > 1)
                    or bool(document_types and len(document_types) > 1)
                ),
                "group_by": [
                    group for enabled, group in (
                        (bool(resolved_driver_ids and len(resolved_driver_ids) > 1), "driver_id"),
                        (bool(document_types and len(document_types) > 1), "document_type"),
                    )
                    if enabled
                ],
                "per_group_limit": (
                    min(top_k, 3)
                    if per_driver_top_k and (group_by_driver or group_by_document_type)
                    else None
                ),
            },
            "completeness": {
                "guaranteed_complete": False,
                "limitations": [
                    intent["limitation"],
                    "Do not sum overlapping event, trip, daily, or driver-period documents.",
                    "STOP_EVENT indicates an observed stop, not proven driver rest.",
                    "POSSIBLE_SPEEDING is not a verified legal violation.",
                ],
            },
        },
        "documents": ranked,
    }
