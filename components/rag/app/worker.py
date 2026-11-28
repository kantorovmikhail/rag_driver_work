from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from config import settings
from embeddings.batching import (
    InputLimitError,
    build_batches,
    tokenize_documents,
)
from embeddings.configuration import EmbeddingConfiguration
from embeddings.models import EmbeddingProviderError
from embeddings.openai_provider import OpenAIEmbeddingProvider
from vector_store import repository
from vector_store.models import cache_key, normalize_for_pgvector, vector_checksum
from .clients import AnalyzerClient, CoreClient, ServiceRequestError


logger = logging.getLogger(__name__)


class IngestionCancelled(RuntimeError):
    pass


class Heartbeat:
    def __init__(self, client: CoreClient, job: dict[str, Any]) -> None:
        self.client = client
        self.job = job
        self.stop_event = threading.Event()
        self.error: Exception | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=settings.heartbeat_interval_seconds + 2)

    def check(self) -> None:
        if self.error is not None:
            raise RuntimeError("Core job heartbeat failed.") from self.error

    def _run(self) -> None:
        while not self.stop_event.wait(settings.heartbeat_interval_seconds):
            try:
                self.client.heartbeat(self.job)
            except Exception as error:
                self.error = error
                self.stop_event.set()
                logger.error(
                    "RAG heartbeat failed for Core job %s; error_type=%s",
                    self.job["id"],
                    type(error).__name__,
                )


def _check_cancelled(client: CoreClient, job: dict[str, Any]) -> None:
    status = client.get_job(job["id"])
    if status.get("cancellation_requested") or status.get("status") == "CANCELLING":
        raise IngestionCancelled("Core job cancellation was requested.")


def _compatible_vector(
    vector: tuple[float, ...],
    dimensions: int,
    checksum: str,
    requested_dimensions: int,
) -> bool:
    if dimensions != requested_dimensions or len(vector) != requested_dimensions:
        return False
    if not all(math.isfinite(value) for value in vector):
        return False
    if not any(value != 0 for value in vector):
        return False
    return vector_checksum(vector) == checksum


def _failure_details(error: Exception) -> dict[str, str]:
    if isinstance(error, EmbeddingProviderError):
        return {"code": error.code, "message": error.safe_message}
    if isinstance(error, InputLimitError):
        return {"code": "INPUT_LIMIT_EXCEEDED", "message": str(error)[:500]}
    if isinstance(error, IngestionCancelled):
        return {"code": "CANCELLED", "message": "Embedding ingestion was cancelled at a batch boundary."}
    if isinstance(error, ServiceRequestError):
        return {"code": error.code, "message": error.safe_message}
    if isinstance(error, SQLAlchemyError):
        return {"code": "DATABASE_UNAVAILABLE", "message": "Vector storage operation failed."}
    if isinstance(error, ValueError):
        return {"code": "INVALID_INGESTION_INPUT", "message": str(error)[:500]}
    return {
        "code": "INGESTION_FAILED",
        "message": "Embedding ingestion failed; inspect service logs using the Core job ID.",
    }


def run_embedding_job(
    *,
    test_id: str,
    corpus_id: str,
    job: dict[str, Any],
    registration: dict[str, Any],
    configuration: EmbeddingConfiguration,
    provider_factory: Callable[[EmbeddingConfiguration], OpenAIEmbeddingProvider] = OpenAIEmbeddingProvider,
) -> None:
    client = CoreClient()
    analyzer = AnalyzerClient()
    run_id = registration["embedding_run_id"]
    index_id = registration["embedding_index_id"]
    heartbeat = Heartbeat(client, job)
    started = time.perf_counter()
    provider = None
    metrics: dict[str, Any] = {
        "processed_documents": 0,
        "api_requests": 0,
        "retry_count": 0,
        "cache_reuse_count": 0,
        "token_usage": {
            "estimated_tokens": 0,
            "local_tokens": 0,
            "provider_reported_tokens": None,
        },
    }
    try:
        client.start_job(job)
        heartbeat.start()
        heartbeat.check()
        client.progress(job, 1, {
            "embedding_run_id": run_id,
            "stage": "LOADING_PUBLISHED_DOCUMENTS",
            **metrics,
        })
        corpus = analyzer.find_corpus(test_id, corpus_id)
        if not corpus or not corpus.get("corpus_valid"):
            raise ValueError("The selected Analyzer corpus is no longer current and published.")
        documents = repository.load_documents(test_id, corpus_id)
        if len(documents) != registration["expected_document_count"]:
            raise ValueError("Published corpus document count changed during ingestion.")
        if not documents:
            raise InputLimitError("The selected corpus contains no documents to embed.")
        for document in documents:
            actual_checksum = hashlib.sha256(
                document["content"].encode("utf-8")
            ).hexdigest()
            if actual_checksum != document["content_checksum"]:
                raise ValueError(f"Document {document['document_id']} content checksum is inconsistent.")
        prepared = tokenize_documents(documents, configuration)
        batches = build_batches(prepared, configuration)
        local_tokens = sum(item.token_count for item in prepared)
        metrics["token_usage"] = {
            "estimated_tokens": int(corpus.get("estimated_token_count") or 0),
            "local_tokens": local_tokens,
            "provider_reported_tokens": None,
        }
        client.progress(job, 5, {
            "embedding_run_id": run_id,
            "stage": "INPUT_VALIDATED",
            **metrics,
        })
        provider = provider_factory(configuration)
        for batch_number, batch in enumerate(batches, start=1):
            heartbeat.check()
            _check_cancelled(client, job)
            existing = repository.read_index_vectors(
                test_id, index_id, [item.document_id for item in batch.inputs]
            )
            batch_cache_keys = {
                item.document_id: cache_key(
                    provider_id=configuration.provider_id,
                    model_id=configuration.model_id,
                    dimensions=configuration.requested_dimensions,
                    input_checksum=item.embedded_text.checksum,
                    configuration_checksum=registration["configuration_checksum"],
                    input_policy=configuration.input_construction_policy,
                    input_version=configuration.input_construction_version,
                )
                for item in batch.inputs
            }
            cache_missing = [
                batch_cache_keys[item.document_id]
                for item in batch.inputs
                if item.document_id not in existing
            ]
            cached = repository.read_cached_vectors(test_id, cache_missing)
            resolved: dict[str, tuple[float, ...]] = {}
            needs_provider = []
            for item in batch.inputs:
                stored = existing.get(item.document_id)
                if (
                    stored
                    and stored["document_content_checksum"] == item.content_checksum
                    and stored["embedded_text_checksum"] == item.embedded_text.checksum
                    and _compatible_vector(
                        stored["vector"],
                        stored["vector_dimensions"],
                        stored["vector_checksum"],
                        configuration.requested_dimensions,
                    )
                ):
                    resolved[item.document_id] = stored["vector"]
                    metrics["cache_reuse_count"] += 1
                    continue
                cache_entry = cached.get(batch_cache_keys[item.document_id])
                if (
                    cache_entry
                    and cache_entry["provider_id"] == configuration.provider_id
                    and cache_entry["model_id"] == configuration.model_id
                    and cache_entry["model_version"] is None
                    and cache_entry["input_checksum"] == item.embedded_text.checksum
                    and cache_entry["configuration_checksum"]
                    == registration["configuration_checksum"]
                    and cache_entry["input_construction_policy"]
                    == configuration.input_construction_policy
                    and cache_entry["input_construction_version"]
                    == configuration.input_construction_version
                    and _compatible_vector(
                        cache_entry["vector"],
                        cache_entry["vector_dimensions"],
                        cache_entry["vector_checksum"],
                        configuration.requested_dimensions,
                    )
                ):
                    resolved[item.document_id] = cache_entry["vector"]
                    metrics["cache_reuse_count"] += 1
                    continue
                needs_provider.append(item)

            if needs_provider:
                batch_started = time.perf_counter()
                response = provider.embed_documents([
                    item.embedded_text.text for item in needs_provider
                ])
                _provider_seconds = time.perf_counter() - batch_started
                if response.dimensions != configuration.requested_dimensions:
                    raise EmbeddingProviderError(
                        "INVALID_DIMENSIONS",
                        "The embedding provider returned an incompatible vector dimension.",
                    )
                if len(response.results) != len(needs_provider):
                    raise EmbeddingProviderError(
                        "MALFORMED_RESPONSE",
                        "The embedding provider returned an incomplete batch.",
                    )
                for item, result in zip(needs_provider, response.results, strict=True):
                    if result.model_id != configuration.model_id:
                        raise EmbeddingProviderError(
                            "MODEL_MISMATCH",
                            "The embedding provider returned a different model identifier.",
                        )
                    vector = result.vector
                    if not _compatible_vector(
                        vector,
                        result.dimensions,
                        vector_checksum(vector),
                        configuration.requested_dimensions,
                    ):
                        raise EmbeddingProviderError(
                            "INVALID_VECTOR",
                            "The provider returned an incompatible vector.",
                        )
                    resolved[item.document_id] = vector
                metrics["api_requests"] += response.request_count
                metrics["retry_count"] += response.retry_count
                if response.provider_tokens is not None:
                    previous_tokens = metrics["token_usage"]["provider_reported_tokens"] or 0
                    metrics["token_usage"]["provider_reported_tokens"] = (
                        previous_tokens + response.provider_tokens
                    )
                metrics["provider_execution_seconds"] = (
                    metrics.get("provider_execution_seconds", 0.0) + _provider_seconds
                )

            records = []
            for item in batch.inputs:
                vector = normalize_for_pgvector(resolved[item.document_id])
                records.append({
                    "document_id": item.document_id,
                    "document_content_checksum": item.content_checksum,
                    "embedded_text_checksum": item.embedded_text.checksum,
                    "vector": vector,
                    "vector_checksum": vector_checksum(vector),
                })
            repository.write_batch(
                test_id,
                index_id,
                corpus_id,
                records,
                configuration=configuration.model_dump(),
                configuration_checksum=registration["configuration_checksum"],
            )
            metrics["processed_documents"] += len(batch.inputs)
            metrics["actual_dimensions"] = configuration.requested_dimensions
            progress = 5 + 90 * metrics["processed_documents"] / len(prepared)
            client.progress(job, min(progress, 95), {
                "embedding_run_id": run_id,
                "stage": "EMBEDDING_BATCH_COMPLETED",
                "batch": batch_number,
                "total_batches": len(batches),
                **metrics,
            })
        heartbeat.check()
        _check_cancelled(client, job)
        current_corpus = analyzer.find_corpus(test_id, corpus_id)
        if not current_corpus or not current_corpus.get("corpus_valid"):
            raise ValueError("The source corpus became stale before index publication.")
        client.publish_embedding_run(test_id, job, run_id, index_id)
        logger.info(
            "Published RAG embedding index; job_id=%s documents=%s vectors=%s cache_reuse=%s",
            job["id"],
            metrics["processed_documents"],
            metrics["processed_documents"],
            metrics["cache_reuse_count"],
        )
    except Exception as error:
        details = _failure_details(error)
        status = "CANCELLED" if isinstance(error, IngestionCancelled) else "FAILED"
        try:
            client.finish_embedding_run(test_id, job, run_id, status, details)
        except Exception as finish_error:
            logger.error(
                "Could not finalize RAG embedding job %s; error_type=%s",
                job.get("id"),
                type(finish_error).__name__,
            )
        logger.error(
            "RAG embedding job %s ended with status=%s code=%s error_type=%s",
            job.get("id"),
            status,
            details["code"],
            type(error).__name__,
        )
    finally:
        heartbeat.stop()
