from concurrent.futures import Future, ThreadPoolExecutor
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
import logging
from pathlib import Path
import threading
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy.exc import SQLAlchemyError

from config import settings
from llm.configuration import LLMConfiguration, SUPPORTED_GENERATION_MODELS
from llm.models import LLMProviderError
from llm.openai_provider import OpenAILLMProvider
from embeddings.configuration import (
    EmbeddingConfiguration,
    SUPPORTED_EMBEDDING_MODELS,
)
from embeddings.models import EmbeddingProviderError
from embeddings.openai_provider import OpenAIEmbeddingProvider
from vector_store import repository
from .clients import AnalyzerClient, CoreClient, ServiceRequestError
from . import history
from .answer import answer_query
from .worker import run_embedding_job
from retrieval.query_understanding import (
    DOCUMENT_TYPES,
    EVIDENCE_QUALITIES,
    LOCAL_TIMEZONE,
)
from retrieval.service import (
    RetrievalError, _query_configuration, _validate_index, search_retrieval,
)


logger = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
templates.env.policies["json.dumps_kwargs"] = {"sort_keys": True, "ensure_ascii": False}
answer_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")
templates.env.filters["answer_markdown"] = lambda value: Markup(answer_markdown.render(value))
templates.env.globals.update({
    "core_public_url": settings.core_public_url.rstrip("/"),
    "generator_public_url": settings.generator_public_url.rstrip("/"),
    "analyzer_public_url": settings.analyzer_public_url.rstrip("/"),
    "rag_public_url": settings.rag_public_url.rstrip("/"),
})


def _readable_timestamp(value: Any) -> str:
    if not value:
        return "Not available"
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except ValueError:
        return str(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


templates.env.filters["readable_timestamp"] = _readable_timestamp
executor = ThreadPoolExecutor(
    max_workers=settings.max_local_jobs,
    thread_name_prefix="rag-embedding",
)
worker_slots = threading.BoundedSemaphore(settings.max_local_jobs)
futures: dict[str, Future] = {}
futures_lock = threading.Lock()
REQUEST_CONFIGURATION_FIELDS = {"model_id", "requested_dimensions"}
DEMONSTRATION_QUESTIONS = {
    "DEMO_Mixed": (
        "What movement evidence is available for DR-001?",
        "What observed stops are described for DR-003?",
        "What does the daily activity summary say about DR-003 on January 5, 2026?",
        "Summarize the published movement evidence for DR-001 and cite the sources.",
    ),
    "DEMO_GPS_Failures": (
        "What GPS signal gaps are described for DR-002?",
        "What activity evidence is available for DR-001?",
    ),
    "DEMO_Baseline": (
        "Do the published documents in this dataset include GPS signal-gap evidence?",
    ),
}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(
    title="GPS Track RAG Answer, Retrieval and Embedding Service",
    version=settings.app_version,
    description="Published Analyzer corpus embedding ingestion and exact-cosine semantic retrieval.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


class RagApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        super().__init__(message)


class EmbeddingRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration: dict[str, Any] = Field(default_factory=dict)


class EmbeddingValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration: dict[str, Any] = Field(default_factory=dict)


class RetrievalTimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_at: datetime | None = None
    end_at: datetime | None = None

    @field_validator("start_at", "end_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Time range bounds must include a timezone.")
        return value

    @model_validator(mode="after")
    def validate_order(self) -> "RetrievalTimeRange":
        if self.start_at and self.end_at and self.start_at >= self.end_at:
            raise ValueError("start_at must be earlier than end_at.")
        return self


class RetrievalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    corpus_id: UUID
    embedding_index_id: UUID
    top_k: int = Field(default=10, ge=1, le=100, strict=True)
    query_mode: Literal["semantic", "advanced"] = "semantic"
    driver_ids: list[UUID] | None = Field(default=None, max_length=20)
    time_range: RetrievalTimeRange | None = None
    document_types: list[Literal[
        "MOVEMENT_SEGMENT",
        "STOP_EVENT",
        "OBSERVATION_GAP",
        "GPS_OUTLIER",
        "POSSIBLE_SPEEDING",
        "CITY_VISIT",
        "CITY_PROXIMITY",
        "TRIP_SUMMARY",
        "DAILY_SUMMARY",
        "DRIVER_PERIOD_SUMMARY",
    ]] | None = Field(default=None, max_length=10)
    evidence_qualities: list[Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"]] | None = Field(
        default=None,
        max_length=4,
    )
    reference_timestamp: datetime | None = None

    @field_validator("query")
    @classmethod
    def require_nonblank_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query text must not be blank.")
        return value

    @field_validator("driver_ids", "document_types", "evidence_qualities")
    @classmethod
    def require_nonempty_filters(cls, value: list[Any] | None) -> list[Any] | None:
        if value is not None and not value:
            raise ValueError("Structured filter lists must not be empty.")
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Structured filter lists must not contain duplicates.")
        return value

    @field_validator("reference_timestamp")
    @classmethod
    def require_aware_reference(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("reference_timestamp must include a timezone.")
        return value


class AssistantForm(BaseModel):
    test_id: UUID
    source_selection: str | None = None
    corpus_id: UUID | None = None
    embedding_index_id: UUID | None = None
    query: str
    top_k: int = 10
    query_mode: str = "semantic"
    driver_ids: list[UUID] | None = None
    document_types: list[str] | None = None
    evidence_qualities: list[str] | None = None
    start_date: date | None = None
    end_date: date | None = None

    @field_validator("source_selection", "corpus_id", "embedding_index_id", "start_date", "end_date", mode="before")
    @classmethod
    def empty_optional_field(cls, value: Any) -> Any:
        return None if value == "" else value

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def require_date_format(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("Use YYYY-MM-DD format.")
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError("Use a valid YYYY-MM-DD date.") from error
        if parsed.isoformat() != value:
            raise ValueError("Use YYYY-MM-DD format.")
        return parsed

    @model_validator(mode="after")
    def validate_dates(self) -> "AssistantForm":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("The start date must not be after the end date.")
        if self.end_date == date.max:
            raise ValueError("The end date is too late.")
        return self


async def _assistant_form(request: Request) -> dict[str, Any]:
    form = await request.form()
    values: dict[str, Any] = dict(form)
    for field in ("driver_ids", "document_types", "evidence_qualities"):
        values[field] = [value for value in form.getlist(field) if value != ""] or None
    return values


@app.exception_handler(RagApiError)
async def rag_error_handler(request: Request, error: RagApiError):
    return JSONResponse(
        status_code=error.status_code,
        content={
            "code": error.code,
            "message": error.message,
            "details": error.details,
            "request_id": request.headers.get("x-request-id"),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, error: RequestValidationError):
    errors = [
        {"loc": item.get("loc"), "type": item.get("type"), "msg": item.get("msg")}
        for item in error.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "code": "VALIDATION_FAILED",
            "message": "Request validation failed.",
            "details": errors,
            "request_id": request.headers.get("x-request-id"),
        },
    )


def _clients() -> tuple[CoreClient, AnalyzerClient]:
    return CoreClient(), AnalyzerClient()


def _raise_dependency_error(error: ServiceRequestError) -> None:
    raise RagApiError(error.status_code, error.code, error.safe_message) from error


def _require_test(test_id: UUID, core: CoreClient) -> dict[str, Any]:
    try:
        test = core.get_test(str(test_id))
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    if test.get("status") != "READY":
        raise RagApiError(409, "TEST_NOT_READY", "The selected test environment is not ready.")
    return test


def _configuration(overrides: dict[str, Any] | None = None) -> EmbeddingConfiguration:
    try:
        unexpected = set(overrides or {}) - REQUEST_CONFIGURATION_FIELDS
        if unexpected:
            raise RagApiError(
                422,
                "INVALID_EMBEDDING_CONFIGURATION",
                "Only model_id and requested_dimensions may be selected per request.",
                {"unsupported_fields": sorted(unexpected)},
            )
        values = EmbeddingConfiguration.from_settings().model_dump()
        values.update(overrides or {})
        return EmbeddingConfiguration.model_validate(values)
    except RagApiError:
        raise
    except ValidationError as error:
        details = [
            {"field": ".".join(str(item) for item in issue["loc"]), "message": issue["msg"]}
            for issue in error.errors()
        ]
        raise RagApiError(422, "INVALID_EMBEDDING_CONFIGURATION", "Embedding configuration is invalid.", details) from error


def _safe_corpus(test_id: UUID, corpus_id: UUID, analyzer: AnalyzerClient) -> dict[str, Any]:
    try:
        corpus = analyzer.find_corpus(str(test_id), str(corpus_id))
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    if not corpus:
        raise RagApiError(404, "CORPUS_NOT_FOUND", "Published Analyzer corpus was not found.")
    if corpus.get("status") != "PUBLISHED":
        raise RagApiError(409, "CORPUS_NOT_PUBLISHED", "The selected Analyzer corpus is not published.")
    if not corpus.get("corpus_valid"):
        raise RagApiError(
            409,
            "CORPUS_STALE",
            "The selected Analyzer corpus is stale and cannot be embedded.",
            {"reasons": corpus.get("corpus_stale_reasons", [])},
        )
    return corpus


def _document_limit_message(document_count: int, maximum: int) -> str:
    return (
        f"This collection contains {document_count} documents, exceeding the configured "
        f"limit of {maximum} documents. This is a server configuration restriction."
    )


def _models_for_api() -> list[dict[str, Any]]:
    return [
        {
            "provider_id": "openai",
            "model_id": model_id,
            "default_dimensions": metadata["dimensions"],
            "custom_dimensions": metadata["custom_dimensions"],
            "capability": "embedding",
            "capability_source": "verified_embedding_model_registry",
        }
        for model_id, metadata in SUPPORTED_EMBEDDING_MODELS.items()
    ]


def _register_and_schedule(
    test_id: UUID,
    corpus_id: UUID,
    configuration: EmbeddingConfiguration,
) -> dict[str, Any]:
    if not settings.credentials_configured:
        raise RagApiError(
            503,
            "CREDENTIALS_NOT_CONFIGURED",
            "OPENAI_API_KEY is not configured in the server environment.",
        )
    if not worker_slots.acquire(blocking=False):
        raise RagApiError(429, "WORKER_CAPACITY_REACHED", "The RAG embedding worker is busy.")
    release_slot = True

    job = None
    registration = None
    run_id = str(uuid4())
    job_configuration = {
        "corpus_id": str(corpus_id),
        "embedding_run_id": run_id,
        "embedding_configuration": configuration.model_dump(),
    }
    try:
        core, analyzer = _clients()
        _require_test(test_id, core)
        corpus = _safe_corpus(test_id, corpus_id, analyzer)
        if int(corpus.get("document_count", 0)) <= 0:
            raise RagApiError(422, "EMPTY_CORPUS", "The selected corpus contains no documents.")
        document_count = int(corpus.get("document_count", 0))
        if document_count > configuration.max_documents:
            raise RagApiError(
                422, "DOCUMENT_LIMIT_EXCEEDED",
                _document_limit_message(document_count, configuration.max_documents),
                {"document_count": document_count, "max_documents": configuration.max_documents},
            )
        job = core.create_job(str(test_id), job_configuration)
        try:
            registration = core.register_embedding_run(
                str(test_id),
                job,
                run_id,
                str(corpus_id),
                configuration.model_dump(),
            )
        except ServiceRequestError:
            core.fail_unregistered_job(job, {
                "code": "EMBEDDING_REGISTRATION_FAILED",
                "message": "Core rejected embedding-run registration.",
            })
            raise
        if registration["reused"]:
            worker_slots.release()
            release_slot = False
            return {
                **registration,
                "job_id": job["id"],
                "status_url": f"/api/v1/tests/{test_id}/embedding-runs/{run_id}",
            }
        try:
            future = executor.submit(
                run_embedding_job,
                test_id=str(test_id),
                corpus_id=str(corpus_id),
                job=job,
                registration=registration,
                configuration=configuration,
            )
        except RuntimeError as error:
            try:
                core.finish_embedding_run(
                    str(test_id),
                    job,
                    run_id,
                    "FAILED",
                    {"code": "WORKER_UNAVAILABLE", "message": "Could not schedule the embedding worker."},
                )
            finally:
                worker_slots.release()
                release_slot = False
            raise RagApiError(503, "WORKER_UNAVAILABLE", "Could not schedule the embedding worker.") from error
        with futures_lock:
            futures[job["id"]] = future
        release_slot = False
        future.add_done_callback(lambda completed, job_id=job["id"]: _worker_finished(job_id, completed))
        return {
            **registration,
            "job_id": job["id"],
            "status_url": f"/api/v1/tests/{test_id}/embedding-runs/{run_id}",
        }
    except Exception:
        if release_slot:
            worker_slots.release()
        raise


def _worker_finished(job_id: str, future: Future) -> None:
    with futures_lock:
        futures.pop(job_id, None)
    worker_slots.release()
    if not future.cancelled() and future.exception() is not None:
        logger.error(
            "RAG worker future failed for Core job %s; error_type=%s",
            job_id,
            type(future.exception()).__name__,
        )


def _index_compatibility(
    index: dict[str, Any],
    current_revision: int,
    corpora: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    corpus = corpora.get(str(index["corpus_id"]))
    is_current = (
        index["dataset_revision"] == current_revision
        and corpus is not None
        and corpus.get("corpus_valid") is True
        and corpus.get("corpus_checksum") == index["corpus_checksum"]
        and corpus.get("driver_identity_snapshot_checksum")
        == index["driver_identity_snapshot_checksum"]
    )
    status = index["status"]
    if status == "READY" and not is_current:
        status = "STALE"
    return {
        **index,
        "status": status,
        "current_compatible": is_current,
    }


def _assistant_source_options(
    test: dict[str, Any],
    corpora: list[dict[str, Any]],
    indexes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if test.get("status") != "READY":
        return []

    options = []
    for corpus in corpora:
        if corpus.get("status") != "PUBLISHED" or corpus.get("corpus_valid") is not True:
            continue
        corpus_id = str(corpus.get("corpus_id", ""))
        for index in indexes:
            if (
                str(index.get("corpus_id")) != corpus_id
                or index.get("status") != "READY"
                or index.get("current_compatible") is not True
            ):
                continue
            try:
                _validate_index(index, test, corpus, corpus_id)
                _query_configuration(index)
            except RetrievalError:
                continue
            model_id = index["model_id"]
            options.append({
                "value": f"{corpus_id}:{index['embedding_index_id']}",
                "corpus_id": corpus_id,
                "embedding_index_id": str(index["embedding_index_id"]),
                "document_count": corpus["document_count"],
                "model_id": model_id,
                "dimensions": index["actual_dimensions"],
                "label": (
                    f"Published collection · {corpus['document_count']} documents · "
                    f"{model_id} embeddings ({index['actual_dimensions']} dimensions) · "
                    f"index created {_readable_timestamp(index.get('created_at'))} · "
                    f"reference {str(index['embedding_index_id'])[:8]}"
                ),
            })
    return options


def _selected_source_ids(
    source_selection: str | None,
    corpus_id: UUID | None,
    embedding_index_id: UUID | None,
) -> tuple[UUID, UUID] | None:
    if source_selection:
        try:
            corpus_value, index_value = source_selection.split(":", maxsplit=1)
            return UUID(corpus_value), UUID(index_value)
        except (ValueError, TypeError):
            return None
    if corpus_id is not None and embedding_index_id is not None:
        return corpus_id, embedding_index_id
    return None


@app.get("/health/live")
def health_live():
    return {"status": "LIVE", "service": "rag", "version": settings.app_version}


@app.get("/health/ready")
def health_ready():
    try:
        storage = repository.database_ready()
    except (SQLAlchemyError, RuntimeError) as error:
        logger.error("RAG storage readiness failed; error_type=%s", type(error).__name__)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "STORAGE_UNAVAILABLE",
                "message": "PostgreSQL with pgvector is not available.",
            },
        ) from error
    return {
        "ready": True,
        "storage": {
            "available": True,
            "vector_extension": storage["vector_extension"],
        },
        "embedding_provider": {
            "provider_id": "openai",
            "configured": settings.credentials_configured,
            "status": "configured" if settings.credentials_configured else "not_configured",
        },
        "generation_provider": {
            "provider_id": settings.llm_provider,
            "model_id": settings.openai_llm_model,
            "configured": settings.credentials_configured,
            "status": "configured" if settings.credentials_configured else "not_configured",
        },
    }


@app.get("/api/v1/providers")
def list_providers():
    return {
        "items": [{
            "provider_id": "openai",
            "provider_type": "embedding",
            "credential_available": settings.credentials_configured,
            "connectivity": "not_checked",
            "configured_model": settings.openai_embedding_model,
            "supported_configured_models": _models_for_api(),
            "model_discovery_status": "not_requested",
        }],
        "llm_provider_selection": {
            "implemented": False,
            "contract": "contracts/llm-provider.md",
        },
    }


@app.get("/api/v1/embedding-models")
def list_embedding_models():
    if not settings.credentials_configured:
        return {
            "provider_id": "openai",
            "credential_available": False,
            "discovery_status": "not_configured",
            "configured_models": _models_for_api(),
            "accessible_models": [],
        }
    configuration = _configuration()
    try:
        provider = OpenAIEmbeddingProvider(configuration)
        discovery = provider.discover_models()
    except EmbeddingProviderError as error:
        return {
            "provider_id": "openai",
            "credential_available": True,
            "discovery_status": "unavailable",
            "error": error.as_dict(),
            "configured_models": _models_for_api(),
            "accessible_models": [],
        }
    accessible = discovery.get("models", [])
    return {
        "provider_id": "openai",
        "credential_available": True,
        "discovery_status": discovery.get("status"),
        "configured_models": _models_for_api(),
        "accessible_models": accessible,
        "error": discovery.get("error"),
    }


@app.get("/api/v1/embeddings/defaults")
def embedding_defaults():
    configuration = _configuration()
    return {
        "configuration": configuration.model_dump(),
        "tokenizer": {
            "name": "cl100k_base",
            "count_type": "local_tokenizer_count",
            "truncation": "disabled",
        },
        "limits": {
            "max_documents": configuration.max_documents,
            "max_document_tokens": configuration.max_document_tokens,
            "max_batch_tokens": configuration.max_batch_tokens,
        },
        "credential_available": settings.credentials_configured,
    }


@app.post("/api/v1/embeddings/validate")
def validate_embeddings(payload: EmbeddingValidationRequest):
    configuration = _configuration(payload.configuration)
    return {
        "valid": True,
        "configuration": configuration.model_dump(),
        "credential_available": settings.credentials_configured,
        "provider_connectivity": "not_checked",
        "provider_usage": "no external API request performed",
    }


@app.post("/api/v1/tests/{test_id}/retrieval/search")
def search_test_documents(test_id: UUID, payload: RetrievalSearchRequest):
    core, analyzer = _clients()
    try:
        return search_retrieval(
            str(test_id),
            payload.model_dump(),
            core=core,
            analyzer=analyzer,
        )
    except RetrievalError as error:
        raise RagApiError(
            error.status_code,
            error.code,
            str(error),
            error.details,
        ) from error
    except ServiceRequestError as error:
        _raise_dependency_error(error)


@app.post("/api/v1/tests/{test_id}/answers")
def create_answer(test_id: UUID, payload: RetrievalSearchRequest):
    core, analyzer = _clients()
    try:
        return answer_query(
            str(test_id),
            payload.model_dump(),
            core=core,
            analyzer=analyzer,
        )
    except RetrievalError as error:
        raise RagApiError(
            error.status_code,
            error.code,
            str(error),
            error.details,
        ) from error
    except ServiceRequestError as error:
        _raise_dependency_error(error)


@app.get("/api/v1/tests/{test_id}/answers")
def list_answer_history(test_id: UUID, limit: int = Query(50, ge=1, le=100)):
    core, _ = _clients()
    _require_test(test_id, core)
    try:
        return {"test_id": str(test_id), "items": history.list_answers(str(test_id), limit)}
    except RuntimeError as error:
        raise RagApiError(503, "ANSWER_HISTORY_UNAVAILABLE", str(error)) from error


@app.get("/api/v1/tests/{test_id}/answers/{answer_id}")
def get_answer_history(test_id: UUID, answer_id: UUID):
    core, _ = _clients()
    _require_test(test_id, core)
    try:
        result = history.get_answer(str(test_id), str(answer_id))
    except RuntimeError as error:
        raise RagApiError(503, "ANSWER_HISTORY_UNAVAILABLE", str(error)) from error
    if result is None:
        raise RagApiError(404, "ANSWER_NOT_FOUND", "The requested answer was not found.")
    return result


@app.get("/api/v1/llm/models")
def list_llm_models():
    configuration = LLMConfiguration.from_settings(settings)
    try:
        provider = OpenAILLMProvider(configured=settings)
    except LLMProviderError as error:
        discovery = {"status": "not_configured", "models": [], "error": error.as_dict()}
    else:
        discovery = provider.discover_models()
    return {
        "provider_id": configuration.provider_id,
        "configured": settings.credentials_configured,
        "default_model_id": configuration.model_id,
        "registry": [
            {"model_id": model_id, **capabilities}
            for model_id, capabilities in SUPPORTED_GENERATION_MODELS.items()
        ],
        "provider_discovery": discovery,
    }


@app.get("/api/v1/tests")
def list_test_environments():
    core, _ = _clients()
    try:
        return {"items": core.list_tests()}
    except ServiceRequestError as error:
        _raise_dependency_error(error)


@app.get("/api/v1/tests/{test_id}/corpora")
def list_test_corpora(test_id: UUID):
    core, analyzer = _clients()
    _require_test(test_id, core)
    try:
        return {
            "test_id": str(test_id),
            "items": analyzer.list_corpora(str(test_id)),
        }
    except ServiceRequestError as error:
        _raise_dependency_error(error)


@app.post("/api/v1/tests/{test_id}/corpora/{corpus_id}/embedding-runs", status_code=202)
def create_embedding_run(
    test_id: UUID,
    corpus_id: UUID,
    payload: EmbeddingRunRequest,
):
    configuration = _configuration(payload.configuration)
    return _register_and_schedule(test_id, corpus_id, configuration)


@app.get("/api/v1/tests/{test_id}/embedding-runs")
def list_test_embedding_runs(
    test_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    core, analyzer = _clients()
    test = _require_test(test_id, core)
    try:
        rows, total = repository.list_embedding_runs(
            str(test_id), limit=limit, offset=offset
        )
        jobs = {
            str(job["id"]): job
            for job in core.list_jobs(str(test_id))
            if job.get("component") == "rag"
        }
        corpora = {
            str(item["corpus_id"]): item
            for item in analyzer.list_corpora(str(test_id))
        }
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    except SQLAlchemyError as error:
        logger.error("Could not list RAG embedding runs; error_type=%s", type(error).__name__)
        raise RagApiError(503, "DATABASE_UNAVAILABLE", "Embedding runs are temporarily unavailable.") from error
    items = []
    for row in rows:
        corpus = corpora.get(str(row["corpus_id"]))
        row["source_current"] = bool(
            corpus
            and corpus.get("corpus_valid")
            and corpus.get("corpus_checksum") == row["corpus_checksum"]
            and corpus.get("driver_identity_snapshot_checksum")
            == row["driver_identity_snapshot_checksum"]
        )
        job = jobs.get(str(row["core_job_id"]))
        row["job"] = {
            "id": job["id"],
            "status": job["status"],
            "progress": job["progress"],
            "result": job.get("result"),
            "error_details": job.get("error_details"),
        } if job else None
        items.append(row)
    return {
        "test_id": str(test_id),
        "dataset_revision": test.get("dataset_revision"),
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/v1/tests/{test_id}/embedding-runs/{run_id}")
def get_test_embedding_run(test_id: UUID, run_id: UUID):
    core, analyzer = _clients()
    _require_test(test_id, core)
    try:
        run = repository.get_embedding_run(str(test_id), str(run_id))
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not read RAG embedding run; error_type=%s", type(error).__name__)
        raise RagApiError(503, "DATABASE_UNAVAILABLE", "Embedding run is temporarily unavailable.") from error
    if run is None:
        raise RagApiError(404, "RUN_NOT_FOUND", "Embedding run was not found.")
    try:
        job = core.get_job(run["core_job_id"])
        corpus = analyzer.find_corpus(str(test_id), run["corpus_id"])
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    run["job"] = {
        "id": job["id"],
        "status": job["status"],
        "progress": job["progress"],
        "result": job.get("result"),
        "error_details": job.get("error_details"),
    }
    run["source_current"] = bool(
        corpus
        and corpus.get("corpus_valid")
        and corpus.get("corpus_checksum") == run["corpus_checksum"]
        and corpus.get("driver_identity_snapshot_checksum")
        == run["driver_identity_snapshot_checksum"]
    )
    run["failed_document_count"] = max(
        0,
        run["expected_document_count"] - run["processed_document_count"],
    ) if run["status"] in {"FAILED", "CANCELLED"} else 0
    return run


@app.post("/api/v1/tests/{test_id}/embedding-runs/{run_id}/cancel", status_code=202)
def cancel_test_embedding_run(test_id: UUID, run_id: UUID):
    core, _ = _clients()
    _require_test(test_id, core)
    try:
        run = repository.get_embedding_run(str(test_id), str(run_id))
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not read RAG embedding run for cancellation; error_type=%s", type(error).__name__)
        raise RagApiError(503, "DATABASE_UNAVAILABLE", "Embedding run is temporarily unavailable.") from error
    if run is None:
        raise RagApiError(404, "RUN_NOT_FOUND", "Embedding run was not found.")
    try:
        job = core.get_job(run["core_job_id"])
        if str(job.get("test_id")) != str(test_id) or job.get("component") != "rag":
            raise RagApiError(409, "STATE_CONFLICT", "The embedding job does not belong to this test.")
        return core.cancel_job(run["core_job_id"])
    except ServiceRequestError as error:
        _raise_dependency_error(error)


@app.get("/api/v1/tests/{test_id}/embedding-indexes")
def list_test_embedding_indexes(test_id: UUID):
    core, analyzer = _clients()
    test = _require_test(test_id, core)
    try:
        corpora = {
            str(item["corpus_id"]): item
            for item in analyzer.list_corpora(str(test_id))
        }
        indexes = repository.list_embedding_indexes(str(test_id))
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not list RAG embedding indexes; error_type=%s", type(error).__name__)
        raise RagApiError(503, "DATABASE_UNAVAILABLE", "Embedding indexes are temporarily unavailable.") from error
    return {
        "test_id": str(test_id),
        "items": [
            _index_compatibility(item, test["dataset_revision"], corpora)
            for item in indexes
        ],
    }


@app.get("/api/v1/tests/{test_id}/embedding-indexes/{index_id}")
def get_test_embedding_index(test_id: UUID, index_id: UUID):
    core, analyzer = _clients()
    test = _require_test(test_id, core)
    try:
        index = repository.get_embedding_index(str(test_id), str(index_id))
        corpora = {
            str(item["corpus_id"]): item
            for item in analyzer.list_corpora(str(test_id))
        }
    except ServiceRequestError as error:
        _raise_dependency_error(error)
    except (SQLAlchemyError, ValueError) as error:
        logger.error("Could not read RAG embedding index; error_type=%s", type(error).__name__)
        raise RagApiError(503, "DATABASE_UNAVAILABLE", "Embedding index is temporarily unavailable.") from error
    if index is None:
        raise RagApiError(404, "INDEX_NOT_FOUND", "Embedding index was not found.")
    return _index_compatibility(index, test["dataset_revision"], corpora)


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    test_id: UUID | None = None,
    notice: str | None = None,
):
    core, analyzer = _clients()
    try:
        tests = core.list_tests()
    except ServiceRequestError as error:
        tests = []
        dependency_error = error.safe_message
    else:
        dependency_error = None
    selected_test = None
    corpora: list[dict[str, Any]] = []
    indexes: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    if test_id is not None:
        try:
            selected_test = _require_test(test_id, core)
            corpora = analyzer.list_corpora(str(test_id))
            indexes = [
                _index_compatibility(item, selected_test["dataset_revision"], {
                    str(corpus["corpus_id"]): corpus for corpus in corpora
                })
                for item in repository.list_embedding_indexes(str(test_id))
            ]
            runs, _ = repository.list_embedding_runs(str(test_id), limit=20)
            for run in runs:
                try:
                    job = core.get_job(run["core_job_id"])
                except ServiceRequestError:
                    job = {"status": run["status"], "progress": 0}
                run["job"] = {
                    "status": job["status"],
                    "progress": job.get("progress", 0),
                }
        except ServiceRequestError as error:
            dependency_error = error.safe_message
        except (SQLAlchemyError, ValueError) as error:
            logger.error("Could not render RAG dashboard; error_type=%s", type(error).__name__)
            dependency_error = "Embedding storage is temporarily unavailable."
    running = any(run.get("job", {}).get("status") in {"PENDING", "RUNNING", "CANCELLING"} for run in runs)
    return templates.TemplateResponse(request, "dashboard.html", {
        "tests": tests,
        "selected_test": selected_test,
        "selected_test_id": str(test_id) if test_id else "",
        "corpora": corpora,
        "indexes": indexes,
        "runs": runs,
        "provider_configured": settings.credentials_configured,
        "provider_model": settings.openai_embedding_model,
        "max_documents": _configuration().max_documents,
        "document_limit_message": _document_limit_message,
        "dependency_error": dependency_error,
        "notice": notice,
        "running": running,
    })


@app.post("/ui/embedding-runs")
def create_embedding_run_from_ui(
    test_id: UUID = Form(...),
    corpus_id: UUID = Form(...),
):
    try:
        result = _register_and_schedule(test_id, corpus_id, _configuration())
    except RagApiError as error:
        return RedirectResponse(
            f"/?test_id={test_id}&notice={error.message}",
            status_code=303,
        )
    return RedirectResponse(
        f"/?test_id={test_id}&notice=Embedding+run+{result['embedding_run_id']}+{result['status']}",
        status_code=303,
    )


def _retrieval_page_context(
    test_id: UUID | None,
    *,
    result: dict[str, Any] | None = None,
    error_message: str | None = None,
    error_details: Any = None,
    submitted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    core, analyzer = _clients()
    tests: list[dict[str, Any]] = []
    corpora: list[dict[str, Any]] = []
    indexes: list[dict[str, Any]] = []
    drivers: list[dict[str, Any]] = []
    source_options: list[dict[str, Any]] = []
    selected_test = None
    dependency_error = None
    try:
        tests = core.list_tests()
    except ServiceRequestError as error:
        dependency_error = error.safe_message
    if test_id is not None and dependency_error is None:
        try:
            selected_test = _require_test(test_id, core)
            corpora = analyzer.list_corpora(str(test_id))
            indexes = [
                _index_compatibility(item, selected_test["dataset_revision"], {
                    str(corpus["corpus_id"]): corpus for corpus in corpora
                })
                for item in repository.list_embedding_indexes(str(test_id))
            ]
            drivers = core.get_drivers(str(test_id)).get("drivers", [])
            source_options = _assistant_source_options(
                selected_test, corpora, indexes
            )
        except ServiceRequestError as error:
            dependency_error = error.safe_message
        except RagApiError as error:
            dependency_error = error.message
        except (SQLAlchemyError, ValueError) as error:
            logger.error("Could not render RAG retrieval page; error_type=%s", type(error).__name__)
            dependency_error = "Retrieval options are temporarily unavailable."
    submitted_values = submitted or {}
    demo_questions = [
        {
            "dataset_name": test["name"],
            "test_id": str(test["id"]),
            "question": question,
        }
        for test in tests
        for question in DEMONSTRATION_QUESTIONS.get(test.get("name"), ())
    ]
    selected_source = submitted_values.get("source_selection")
    if not selected_source and len(source_options) == 1:
        selected_source = source_options[0]["value"]
    selected_source_option = next(
        (item for item in source_options if item["value"] == selected_source),
        None,
    )
    return {
        "tests": tests,
        "selected_test": selected_test,
        "selected_test_id": str(test_id) if test_id else "",
        "corpora": corpora,
        "indexes": indexes,
        "assistant_source_options": source_options,
        "selected_source": selected_source or "",
        "selected_source_option": selected_source_option,
        "can_ask": bool(source_options) and (
            len(source_options) == 1 or selected_source_option is not None
        ),
        "configured_llm_model": settings.openai_llm_model,
        "configured_llm_temperature": settings.llm_temperature,
        "configured_llm_max_output_tokens": settings.llm_max_output_tokens,
        "demo_questions": demo_questions,
        "drivers": drivers,
        "document_types": sorted(DOCUMENT_TYPES),
        "evidence_qualities": sorted(EVIDENCE_QUALITIES),
        "result": result,
        "error_message": error_message,
        "error_details": error_details,
        "dependency_error": dependency_error,
        "submitted": submitted_values,
    }


@app.get("/retrieval", response_class=HTMLResponse)
def retrieval_inspection_page(request: Request, test_id: UUID | None = None):
    return templates.TemplateResponse(
        request,
        "retrieval.html",
        _retrieval_page_context(test_id),
    )


@app.get("/assistant", response_class=HTMLResponse)
def assistant_page(
    request: Request,
    test_id: UUID | None = None,
    question: str | None = Query(default=None, max_length=4000),
):
    context = _retrieval_page_context(
        test_id, submitted={"query": question or ""}
    )
    context["history_items"] = []
    if test_id is not None and context.get("selected_test"):
        try:
            context["history_items"] = history.list_answers(str(test_id), 20)
        except RuntimeError:
            context["dependency_error"] = "Answer history is temporarily unavailable."
    return templates.TemplateResponse(request, "assistant.html", context)


@app.post("/ui/answers", response_class=HTMLResponse)
def submit_answer_from_ui(
    request: Request,
    values: dict[str, Any] = Depends(_assistant_form),
):
    submitted = {
        "source_selection": values.get("source_selection", ""),
        "query": values.get("query", ""),
        "top_k": values.get("top_k", 10),
        "query_mode": values.get("query_mode", "semantic"),
        "driver_ids": values.get("driver_ids") or [],
        "document_types": values.get("document_types") or [],
        "evidence_qualities": values.get("evidence_qualities") or [],
        "start_date": values.get("start_date", ""),
        "end_date": values.get("end_date", ""),
    }
    try:
        form = AssistantForm.model_validate(values)
    except ValidationError as error:
        try:
            selected_test_id = UUID(str(values.get("test_id", "")))
        except ValueError:
            selected_test_id = None
        errors = error.errors(include_url=False, include_context=False, include_input=False)
        fields = {item["loc"][0] for item in errors if item["loc"]}
        if fields & {"start_date", "end_date"}:
            message = "Enter valid dates in YYYY-MM-DD format."
        elif not fields:
            message = "The start date must not be after the end date, and the end date must be valid."
        else:
            message = "Check the question and advanced settings, then try again."
        context = _retrieval_page_context(selected_test_id, submitted=submitted)
        history_items = []
        if selected_test_id is not None and context.get("selected_test"):
            try:
                history_items = history.list_answers(str(selected_test_id), 20)
            except RuntimeError:
                context["dependency_error"] = "Answer history is temporarily unavailable."
        context.update(error_message=message, error_details=errors, history_items=history_items)
        return templates.TemplateResponse(request, "assistant.html", context)

    test_id = form.test_id
    source_selection = form.source_selection
    corpus_id = form.corpus_id
    embedding_index_id = form.embedding_index_id
    query = form.query
    top_k = form.top_k
    query_mode = form.query_mode
    driver_ids = form.driver_ids
    document_types = form.document_types
    evidence_qualities = form.evidence_qualities
    start_date = form.start_date
    end_date = form.end_date
    selected_source = _selected_source_ids(
        source_selection, corpus_id, embedding_index_id
    )
    source_value = (
        f"{selected_source[0]}:{selected_source[1]}"
        if selected_source else ""
    )
    payload: dict[str, Any] = {
        "query": query,
        "top_k": top_k,
        "query_mode": query_mode,
        "driver_ids": driver_ids,
        "document_types": document_types,
        "evidence_qualities": evidence_qualities,
    }
    if selected_source:
        payload["corpus_id"], payload["embedding_index_id"] = selected_source
    if start_date:
        payload["time_range"] = {
            "start_at": datetime.combine(start_date, time.min, tzinfo=LOCAL_TIMEZONE),
            "end_at": (
                datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=LOCAL_TIMEZONE)
                if end_date else None
            ),
        }
    elif end_date:
        payload["time_range"] = {
            "end_at": datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=LOCAL_TIMEZONE),
        }

    result = None
    error_message = None
    error_details = None
    submitted = {
        "source_selection": source_value,
        "query": query,
        "top_k": top_k,
        "query_mode": query_mode,
        "driver_ids": [str(item) for item in driver_ids or []],
        "document_types": document_types or [],
        "evidence_qualities": evidence_qualities or [],
        "start_date": start_date.isoformat() if start_date else "",
        "end_date": end_date.isoformat() if end_date else "",
    }
    context = _retrieval_page_context(
        test_id,
        submitted=submitted,
    )
    available_sources = {
        item["value"] for item in context["assistant_source_options"]
    }
    if selected_source is None:
        error_message = (
            "Choose a current document collection and compatible vector index "
            "in Advanced settings."
        )
    elif source_value not in available_sources:
        error_message = (
            "That search source is no longer current or compatible. "
            "Choose an available source in Advanced settings."
        )
    else:
        try:
            validated = RetrievalSearchRequest.model_validate(payload)
            core, analyzer = _clients()
            result = answer_query(
                str(test_id),
                validated.model_dump(),
                core=core,
                analyzer=analyzer,
            )
        except ValidationError as error:
            error_message = "The assistant form contains invalid values."
            error_details = error.errors(include_url=False, include_context=False)
        except RetrievalError as error:
            error_message = str(error)
            error_details = {"code": error.code, "details": error.details}
        except ServiceRequestError as error:
            error_message = error.safe_message
    context["error_message"] = error_message
    context["error_details"] = error_details
    context["result"] = result
    try:
        context["history_items"] = history.list_answers(str(test_id), 20)
    except RuntimeError:
        context["history_items"] = []
        context["dependency_error"] = "Answer history is temporarily unavailable."
    return templates.TemplateResponse(request, "assistant.html", context)


@app.post("/ui/retrieval", response_class=HTMLResponse)
def search_from_retrieval_ui(
    request: Request,
    test_id: UUID = Form(...),
    corpus_id: UUID = Form(...),
    embedding_index_id: UUID = Form(...),
    query: str = Form(...),
    top_k: int = Form(10),
    query_mode: str = Form("semantic"),
    driver_ids: list[UUID] | None = Form(default=None),
    document_types: list[str] | None = Form(default=None),
    evidence_qualities: list[str] | None = Form(default=None),
    start_date: date | None = Form(default=None),
    end_date: date | None = Form(default=None),
):
    submitted = {
        "corpus_id": str(corpus_id),
        "embedding_index_id": str(embedding_index_id),
        "query": query,
        "top_k": top_k,
        "query_mode": query_mode,
        "driver_ids": [str(item) for item in driver_ids or []],
        "document_types": document_types or [],
        "evidence_qualities": evidence_qualities or [],
        "start_date": start_date.isoformat() if start_date else "",
        "end_date": end_date.isoformat() if end_date else "",
    }
    payload: dict[str, Any] = {
        "query": query,
        "corpus_id": corpus_id,
        "embedding_index_id": embedding_index_id,
        "top_k": top_k,
        "query_mode": query_mode,
        "driver_ids": driver_ids,
        "document_types": document_types,
        "evidence_qualities": evidence_qualities,
    }
    if start_date:
        payload["time_range"] = {
            "start_at": datetime.combine(start_date, time.min, tzinfo=LOCAL_TIMEZONE),
            "end_at": (
                datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=LOCAL_TIMEZONE)
                if end_date else None
            ),
        }
    elif end_date:
        payload["time_range"] = {
            "end_at": datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=LOCAL_TIMEZONE),
        }

    result = None
    error_message = None
    error_details = None
    try:
        validated = RetrievalSearchRequest.model_validate(payload)
        core, analyzer = _clients()
        result = search_retrieval(
            str(test_id),
            validated.model_dump(),
            core=core,
            analyzer=analyzer,
        )
    except ValidationError as error:
        error_message = "The retrieval form contains invalid values."
        error_details = error.errors(include_url=False, include_context=False)
    except RetrievalError as error:
        error_message = str(error)
        error_details = {"code": error.code, "details": error.details}
    except ServiceRequestError as error:
        error_message = error.safe_message

    return templates.TemplateResponse(
        request,
        "retrieval.html",
        _retrieval_page_context(
            test_id,
            result=result,
            error_message=error_message,
            error_details=error_details,
            submitted=submitted,
        ),
    )
