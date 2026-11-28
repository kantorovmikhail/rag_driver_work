from __future__ import annotations

import logging
import multiprocessing
import threading
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from engine.configuration import AnalysisConfig
from engine.version import ANALYZER_VERSION

from . import database
from .config import settings
from .core_client import CoreClient, CoreRequestError
from .worker import run_analysis_job


logger = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
templates.env.globals.update({
    "core_public_url": settings.core_public_url.rstrip("/"),
    "generator_public_url": settings.generator_public_url.rstrip("/"),
    "analyzer_public_url": settings.analyzer_public_url.rstrip("/"),
    "rag_public_url": settings.rag_public_url.rstrip("/"),
})
executor = ProcessPoolExecutor(
    max_workers=settings.max_local_jobs,
    mp_context=multiprocessing.get_context("spawn"),
)
active_jobs: set[str] = set()
active_jobs_lock = threading.Lock()


class AnalysisRequest(BaseModel):
    analysis_configuration: dict[str, Any] = Field(default_factory=dict)
    geographic_enrichment: dict[str, Any] = Field(default_factory=dict)


class ActivateRequest(BaseModel):
    analysis_run_id: UUID
    corpus_id: UUID


class ApiError(Exception):
    def __init__(
        self, status_code: int, code: str, message: str,
        details: Any = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        super().__init__(message)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(
    title="GPS Track RAG Analyzer API",
    version=ANALYZER_VERSION,
    description="Revision-bound analysis, persisted evidence, and semantic corpora.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
app.add_exception_handler(ApiError, lambda request, exc: JSONResponse(
    status_code=exc.status_code,
    content={
        "code": exc.code,
        "message": exc.message,
        "details": exc.details,
        "request_id": request.headers.get("x-request-id"),
    },
))


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={
        "code": "VALIDATION_FAILED",
        "message": "Request validation failed.",
        "details": exc.errors(include_context=False),
        "request_id": request.headers.get("x-request-id"),
    })


def _core() -> CoreClient:
    return CoreClient()


def _core_error(error: CoreRequestError) -> ApiError:
    payload = error.details if isinstance(error.details, dict) else {}
    return ApiError(
        error.status_code,
        payload.get("code", "CORE_REQUEST_FAILED"),
        payload.get("message", "The Core request failed."),
        payload.get("details", error.details),
    )


def _get_run_or_404(test_id: UUID, run_id: UUID) -> dict[str, Any]:
    try:
        record = database.get_analysis_run(str(test_id), str(run_id), _core())
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        logger.exception("Could not read Analyzer run %s for test %s", run_id, test_id)
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Analysis results are temporarily unavailable.") from error
    if record is None:
        raise ApiError(404, "NOT_FOUND", "Analysis run was not found.")
    return record


def _freshness(
    test_id: UUID,
    run: dict[str, Any],
    corpus: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        core = _core()
        current_test = core.get_test(str(test_id))
        directory = core.get_directory(str(test_id))
    except CoreRequestError as error:
        raise _core_error(error) from error
    current_revision = current_test["dataset_revision"]
    from engine.semantic import snapshot_driver_directory
    identity_checksum = snapshot_driver_directory(directory).checksum
    reasons: list[str] = []
    if run.get("dataset_revision") != current_revision:
        reasons.append("DATASET_REVISION_CHANGED")
    base_valid = run.get("dataset_revision") == current_revision
    corpus_reasons = list(reasons)
    if (
        corpus is not None
        and corpus.get("driver_identity_snapshot_checksum") != identity_checksum
    ):
        corpus_reasons.append("DRIVER_IDENTITY_CHANGED")
    return {
        "base_result_valid": base_valid,
        "base_result_stale_reasons": reasons,
        "corpus_valid": not corpus_reasons,
        "corpus_stale_reasons": corpus_reasons,
        "current_dataset_revision": current_revision,
        "current_driver_identity_snapshot_checksum": identity_checksum,
    }


def _decorate_run(test_id: UUID, run: dict[str, Any]) -> dict[str, Any]:
    output = dict(run)
    corpora = database.get_run_corpora(
        str(test_id), str(run["analysis_run_id"]), _core()
    )
    if corpora:
        corpus_states = [
            {"corpus": corpus, **_freshness(test_id, run, corpus)}
            for corpus in corpora
        ]
        output["corpora"] = corpus_states
        output.update({
            "base_result_valid": all(item["base_result_valid"] for item in corpus_states),
            "base_result_stale_reasons": sorted({
                reason for item in corpus_states for reason in item["base_result_stale_reasons"]
            }),
            "corpus_valid": any(item["corpus_valid"] for item in corpus_states),
            "corpus_stale_reasons": sorted({
                reason for item in corpus_states for reason in item["corpus_stale_reasons"]
            }),
        })
    else:
        output.update(_freshness(test_id, run))
        output["corpora"] = []
        output["corpus_valid"] = None
        output["corpus_stale_reasons"] = []
    try:
        job = _core().get_job(str(run["job_id"]))
        output["job"] = job
        output["progress_stage"] = (job.get("result") or {}).get("stage")
    except CoreRequestError as error:
        if error.status_code != 404:
            raise _core_error(error) from error
        output["job"] = None
        output["progress_stage"] = None
    return output


@app.get("/health/live")
def health_live():
    return {"status": "LIVE", "analyzer_version": ANALYZER_VERSION}


@app.get("/health/ready")
def health_ready():
    dependencies: dict[str, Any] = {}
    if (
        not settings.analyzer_db_password
        or settings.analyzer_db_password == "replace-analyzer-runtime-password"
    ):
        dependencies["database"] = False
        dependencies["database_error"] = "ANALYZER_DB_PASSWORD_NOT_CONFIGURED"
    else:
        try:
            dependencies["database"] = database.database_ready()
        except SQLAlchemyError as error:
            dependencies["database"] = False
            dependencies["database_error"] = type(error).__name__
    dependencies["core"] = _core().health()
    geographic_enabled = settings.geographic_enrichment_enabled
    geographic_available = (
        not geographic_enabled
        or (
            settings.osm_pbf_path.is_file()
            and settings.osm_way_index_path.is_file()
        )
    )
    dependencies["geographic_enrichment"] = (
        "available" if geographic_available and geographic_enabled
        else "disabled" if not geographic_enabled
        else "degraded"
    )
    required_ready = bool(dependencies["database"] and dependencies["core"])
    response = {
        "ready": required_ready,
        "status": "READY" if required_ready else "NOT_READY",
        "dependencies": dependencies,
        "degraded": not geographic_available,
    }
    if not required_ready:
        return JSONResponse(status_code=503, content=response)
    return response


@app.get("/api/v1/analysis/defaults")
def analysis_defaults():
    return {
        "analysis_configuration": AnalysisConfig().model_dump(mode="json"),
        "chunking_strategies": [
            {
                "strategy_id": "hierarchical-baseline",
                "strategy_version": "1.0.0",
                "description": "Compact descriptions of detected GPS events.",
            },
            {
                "strategy_id": "hierarchical-enriched",
                "strategy_version": "1.0.0",
                "description": "Detailed descriptions including available speed measurements and geographic information.",
            },
        ],
        "geographic_enrichment": {
            "enabled": settings.geographic_enrichment_enabled,
            "required": settings.geographic_enrichment_required,
        },
        "long_stop_threshold_minutes": settings.long_stop_threshold_minutes,
        "maximum_page_size": 100,
        "analyzer_version": ANALYZER_VERSION,
    }


@app.post("/api/v1/analysis/validate")
def validate_analysis(payload: AnalysisRequest):
    try:
        configuration = AnalysisConfig.model_validate(payload.analysis_configuration)
    except ValidationError as error:
        raise ApiError(
            422, "VALIDATION_FAILED", "Analysis configuration is invalid.",
            error.errors(include_context=False),
        ) from error
    geographic = payload.geographic_enrichment
    enabled = geographic.get("enabled", settings.geographic_enrichment_enabled)
    required = geographic.get("required", settings.geographic_enrichment_required)
    if not isinstance(enabled, bool) or not isinstance(required, bool):
        raise ApiError(422, "VALIDATION_FAILED", "Geographic flags must be booleans.")
    return {
        "valid": True,
        "analysis_configuration": configuration.model_dump(mode="json"),
        "geographic_enrichment": {"enabled": enabled, "required": required},
        "warnings": (
            ["Geographic data or index is unavailable; results may be degraded."]
            if enabled and (
                not settings.osm_pbf_path.is_file()
                or not settings.osm_way_index_path.is_file()
            ) and not required else []
        ),
    }


@app.post("/api/v1/tests/{test_id}/analysis-runs", status_code=202)
def create_analysis_run(test_id: UUID, payload: AnalysisRequest):
    try:
        test = _core().get_test(str(test_id))
    except CoreRequestError as error:
        raise _core_error(error) from error
    if test.get("status") != "READY":
        raise ApiError(409, "STATE_CONFLICT", "The selected test environment is not READY.")
    try:
        database.authorized_test_schema(str(test_id), test)
        analysis_configuration = AnalysisConfig.model_validate(
            payload.analysis_configuration
        ).model_dump(mode="json")
    except ValidationError as error:
        raise ApiError(
            422, "VALIDATION_FAILED", "Analysis configuration is invalid.",
            error.errors(include_context=False),
        ) from error
    except ValueError as error:
        raise ApiError(500, "INFRASTRUCTURE_UNAVAILABLE", str(error)) from error
    geographic = payload.geographic_enrichment or {
        "enabled": settings.geographic_enrichment_enabled,
        "required": settings.geographic_enrichment_required,
    }
    if not isinstance(geographic.get("enabled", False), bool) or not isinstance(
        geographic.get("required", False), bool
    ):
        raise ApiError(422, "VALIDATION_FAILED", "Geographic flags must be booleans.")
    run_id = str(uuid4())
    configuration = {
        "analysis_run_id": run_id,
        "analysis_configuration": analysis_configuration,
        "geographic_enrichment": geographic,
        "analyzer_version": ANALYZER_VERSION,
        "enrichment_configuration": geographic,
    }
    with active_jobs_lock:
        if len(active_jobs) >= settings.max_local_jobs:
            raise ApiError(409, "STATE_CONFLICT", "Analyzer worker capacity is full.")
        reservation = f"submitting:{run_id}"
        active_jobs.add(reservation)
    job = None
    run_registered = False
    try:
        job = _core().create_job(str(test_id), configuration)
        _core().register_run(str(test_id), job, run_id, configuration)
        run_registered = True
        with active_jobs_lock:
            active_jobs.discard(reservation)
            active_jobs.add(job["id"])
        future: Future[dict[str, Any]] = executor.submit(
            run_analysis_job, str(test_id), run_id, job, configuration
        )
        future.add_done_callback(lambda _: _forget_job(job["id"]))
    except CoreRequestError as error:
        with active_jobs_lock:
            active_jobs.discard(reservation)
            if job:
                active_jobs.discard(job["id"])
        if job:
            try:
                details = {"code": "WORKER_UNAVAILABLE"}
                if run_registered:
                    _core().finish(str(test_id), job, run_id, "FAILED", details)
                else:
                    _core().request(
                        "POST",
                        f"/api/v1/jobs/{job['id']}/fail",
                        json={
                            "worker_id": job["worker_id"],
                            "lease_token": job["lease_token"],
                            "error_details": details,
                        },
                    )
            except CoreRequestError:
                logger.exception("Unable to release failed analysis job %s", job["id"])
        raise _core_error(error) from error
    except Exception as error:
        with active_jobs_lock:
            active_jobs.discard(reservation)
            if job:
                active_jobs.discard(job["id"])
        if job:
            try:
                details = {
                    "code": "WORKER_SCHEDULING_FAILED",
                    "message": str(error)[:1000],
                }
                if run_registered:
                    _core().finish(str(test_id), job, run_id, "FAILED", details)
                else:
                    _core().request(
                        "POST",
                        f"/api/v1/jobs/{job['id']}/fail",
                        json={
                            "worker_id": job["worker_id"],
                            "lease_token": job["lease_token"],
                            "error_details": details,
                        },
                    )
            except CoreRequestError:
                logger.exception("Unable to release unscheduled analysis job %s", job["id"])
        logger.exception("Could not schedule Analyzer worker for test %s", test_id)
        raise ApiError(503, "WORKER_UNAVAILABLE", "Could not schedule an Analyzer worker.") from error
    return {
        "analysis_run_id": run_id,
        "job_id": job["id"],
        "status": "PENDING",
        "dataset_revision": test.get("dataset_revision"),
        "status_url": f"/api/v1/tests/{test_id}/analysis-runs/{run_id}",
    }


def _forget_job(job_id: str) -> None:
    with active_jobs_lock:
        active_jobs.discard(job_id)


@app.get("/api/v1/tests/{test_id}/analysis-runs")
def list_analysis_runs(
    test_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    try:
        result = database.list_analysis_runs(str(test_id), _core(), page, page_size)
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        logger.exception("Could not list Analyzer runs for test %s", test_id)
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Analysis runs are temporarily unavailable.") from error
    result["items"] = [_decorate_run(test_id, item) for item in result["items"]]
    return result


@app.get("/api/v1/tests/{test_id}/analysis-runs/{run_id}")
def get_analysis_run(test_id: UUID, run_id: UUID):
    return _decorate_run(test_id, _get_run_or_404(test_id, run_id))


@app.post("/api/v1/tests/{test_id}/analysis-runs/{run_id}/cancel", status_code=202)
def cancel_analysis_run(test_id: UUID, run_id: UUID):
    run = _get_run_or_404(test_id, run_id)
    if run["status"] not in ("PENDING", "RUNNING"):
        raise ApiError(409, "STATE_CONFLICT", "Only active analysis runs can be cancelled.")
    try:
        job = _core().cancel(run["job_id"])
    except CoreRequestError as error:
        raise _core_error(error) from error
    return {"analysis_run_id": str(run_id), "job": job}


@app.get("/api/v1/tests/{test_id}/analysis-runs/{run_id}/events")
def list_events(
    test_id: UUID,
    run_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    driver_id: UUID | None = None,
    event_type: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    evidence_quality: str | None = None,
):
    _get_run_or_404(test_id, run_id)
    try:
        return database.get_run_events(
            str(test_id), str(run_id), _core(), page=page, page_size=page_size,
            driver_id=str(driver_id) if driver_id else None,
            event_type=event_type, start_at=start_at, end_at=end_at,
            evidence_quality=evidence_quality,
        )
    except (CoreRequestError, SQLAlchemyError, ValueError) as error:
        if isinstance(error, CoreRequestError):
            raise _core_error(error) from error
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Events are temporarily unavailable.") from error


@app.get("/api/v1/tests/{test_id}/analysis-runs/{run_id}/trips")
def list_trips(
    test_id: UUID,
    run_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    driver_id: UUID | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
):
    _get_run_or_404(test_id, run_id)
    try:
        return database.get_run_trips(
            str(test_id), str(run_id), _core(), page=page, page_size=page_size,
            driver_id=str(driver_id) if driver_id else None,
            start_at=start_at, end_at=end_at,
        )
    except (CoreRequestError, SQLAlchemyError, ValueError) as error:
        if isinstance(error, CoreRequestError):
            raise _core_error(error) from error
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Trips are temporarily unavailable.") from error


@app.get("/api/v1/tests/{test_id}/analysis-runs/{run_id}/summaries")
def list_summaries(
    test_id: UUID,
    run_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    driver_id: UUID | None = None,
    summary_type: str | None = Query(None, pattern="^(DAILY|DRIVER_PERIOD)$"),
    local_date: date | None = None,
):
    _get_run_or_404(test_id, run_id)
    try:
        return database.get_run_summaries(
            str(test_id), str(run_id), _core(), page=page, page_size=page_size,
            driver_id=str(driver_id) if driver_id else None,
            summary_type=summary_type, local_date=local_date,
        )
    except (CoreRequestError, SQLAlchemyError, ValueError) as error:
        if isinstance(error, CoreRequestError):
            raise _core_error(error) from error
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Summaries are temporarily unavailable.") from error


@app.get("/api/v1/tests/{test_id}/analysis-runs/{run_id}/corpora")
def list_run_corpora(test_id: UUID, run_id: UUID):
    run = _get_run_or_404(test_id, run_id)
    try:
        corpora = database.get_run_corpora(str(test_id), str(run_id), _core())
    except (CoreRequestError, SQLAlchemyError, ValueError) as error:
        if isinstance(error, CoreRequestError):
            raise _core_error(error) from error
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Corpora are temporarily unavailable.") from error
    return {
        "items": [
            {"corpus": corpus, **_freshness(test_id, run, corpus)}
            for corpus in corpora
        ],
        "total": len(corpora),
    }


@app.get("/api/v1/tests/{test_id}/corpora/{corpus_id}/documents")
def list_documents(
    test_id: UUID,
    corpus_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    driver_id: UUID | None = None,
    document_type: str | None = None,
    event_type: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    local_date: date | None = None,
    evidence_quality: str | None = None,
    geographic_place: str | None = Query(None, max_length=128),
):
    try:
        corpus = database.get_corpus(str(test_id), str(corpus_id), _core())
        if corpus is None:
            raise ApiError(404, "NOT_FOUND", "Document corpus was not found.")
        freshness = _freshness(test_id, {
            "dataset_revision": corpus["dataset_revision"],
            "driver_identity_snapshot_checksum": corpus["driver_identity_snapshot_checksum"],
        }, corpus)
        result = database.list_documents(
            str(test_id), str(corpus_id), _core(), page=page, page_size=page_size,
            driver_id=str(driver_id) if driver_id else None,
            document_type=document_type, event_type=event_type,
            start_at=start_at, end_at=end_at, local_date=local_date,
            evidence_quality=evidence_quality, geographic_place=geographic_place,
        )
        result["corpus"] = corpus
        result.update(freshness)
        return result
    except ApiError:
        raise
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Documents are temporarily unavailable.") from error


@app.get("/api/v1/tests/{test_id}/corpora/{corpus_id}/documents/{document_id}")
def get_document(test_id: UUID, corpus_id: UUID, document_id: UUID):
    try:
        corpus = database.get_corpus(str(test_id), str(corpus_id), _core())
        if corpus is None:
            raise ApiError(404, "NOT_FOUND", "Document corpus was not found.")
        document = database.get_document(
            str(test_id), str(corpus_id), str(document_id), _core()
        )
        if document is None:
            raise ApiError(404, "NOT_FOUND", "Semantic document was not found.")
        validity = _freshness(test_id, {
            "dataset_revision": corpus["dataset_revision"],
            "driver_identity_snapshot_checksum": corpus["driver_identity_snapshot_checksum"],
        }, corpus)
        return {"document": document, "corpus": corpus, "validity": validity}
    except ApiError:
        raise
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Document is temporarily unavailable.") from error


@app.get("/api/v1/tests/{test_id}/active-analysis")
def get_active_analysis(test_id: UUID):
    try:
        selection = database.get_active_selection(str(test_id), _core())
        if selection is None:
            return {"active": False, "selection": None}
        run = _get_run_or_404(test_id, UUID(selection["analysis_run_id"]))
        corpus = database.get_corpus(str(test_id), selection["corpus_id"], _core())
        if corpus is None:
            raise ApiError(500, "PERSISTENCE_ERROR", "Active corpus reference is missing.")
        return {
            "active": True,
            "selection": selection,
            "validity": _freshness(test_id, run, corpus),
        }
    except ApiError:
        raise
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Active analysis is temporarily unavailable.") from error


@app.post("/api/v1/tests/{test_id}/active-analysis")
def select_active_analysis(test_id: UUID, payload: ActivateRequest):
    try:
        selection = _core().activate(
            str(test_id), str(payload.analysis_run_id), str(payload.corpus_id)
        )
    except CoreRequestError as error:
        raise _core_error(error) from error
    return {"active": True, "selection": selection}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, test_id: UUID | None = None):
    try:
        core = _core()
        tests = core.request("GET", "/api/v1/tests", params={"limit": 100})["items"]
        selected_test = None
        test_statistics = None
        active = None
        active_validity = None
        runs: list[dict[str, Any]] = []
        if test_id is not None:
            selected_test = core.get_test(str(test_id))
            test_statistics = core.request(
                "GET", f"/api/v1/tests/{test_id}/statistics"
            )
            runs = database.list_analysis_runs(str(test_id), core, 1, 25)["items"]
            runs = [_decorate_run(test_id, run) for run in runs]
            active = database.get_active_selection(str(test_id), core)
            if active is not None:
                active_run = database.get_analysis_run(
                    str(test_id), active["analysis_run_id"], core
                )
                active_corpus = database.get_corpus(str(test_id), active["corpus_id"], core)
                if active_run and active_corpus:
                    active_validity = _freshness(test_id, active_run, active_corpus)
    except CoreRequestError as error:
        raise _core_error(error) from error
    except (SQLAlchemyError, ValueError) as error:
        logger.exception("Could not render Analyzer dashboard.")
        raise ApiError(503, "SERVICE_UNAVAILABLE", "Analyzer dashboard is temporarily unavailable.") from error
    return templates.TemplateResponse(request, "dashboard.html", {
        "tests": tests,
        "selected_test": selected_test,
        "test_statistics": test_statistics,
        "selected_test_id": str(test_id) if test_id else None,
        "runs": runs,
        "active": active,
        "active_validity": active_validity,
        "defaults": AnalysisConfig().model_dump(mode="json"),
        "geographic_enabled": settings.geographic_enrichment_enabled,
    })


@app.post("/ui/analysis")
def start_analysis_from_ui(
    test_id: UUID = Form(...),
    timezone: str = Form("Asia/Almaty"),
    stop_radius_meters: float = Form(50),
    stop_minimum_duration_seconds: float = Form(300),
    enable_geography: bool = Form(False),
    chunking_strategy_id: str = Form("hierarchical-baseline"),
):
    if chunking_strategy_id not in {
        "hierarchical-baseline",
        "hierarchical-enriched",
    }:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "Unknown semantic chunking strategy.",
        )
    payload = AnalysisRequest(
        analysis_configuration={
            **AnalysisConfig().model_dump(mode="json"),
            "timezone": timezone,
            "stop_detection": {
                **AnalysisConfig().stop_detection.model_dump(mode="json"),
                "radius_meters": stop_radius_meters,
                "minimum_duration_seconds": stop_minimum_duration_seconds,
            },
            "chunking": {
                "strategy_id": chunking_strategy_id,
                "strategy_version": "1.0.0",
            },
        },
        geographic_enrichment={"enabled": enable_geography, "required": False},
    )
    created = create_analysis_run(test_id, payload)
    return RedirectResponse(
        f"/?test_id={test_id}&analysis_run_id={created['analysis_run_id']}",
        status_code=303,
    )


@app.get("/analysis-runs/{run_id}", response_class=HTMLResponse)
def run_page(request: Request, run_id: UUID, test_id: UUID):
    run = _decorate_run(test_id, _get_run_or_404(test_id, run_id))
    try:
        directory = _core().get_directory(str(test_id))
    except CoreRequestError as error:
        raise _core_error(error) from error
    drivers = (
        {str(item["driver_id"]): item for item in directory["drivers"]}
        if directory.get("dataset_revision") == run.get("dataset_revision")
        else {}
    )
    corpora = database.get_run_corpora(str(test_id), str(run_id), _core())
    events = database.get_run_events(
        str(test_id), str(run_id), _core(), page=1, page_size=20
    ) if run["status"] == "COMPLETED" else {"items": [], "total": 0}
    trips = database.get_run_trips(
        str(test_id), str(run_id), _core(), page=1, page_size=20
    ) if run["status"] == "COMPLETED" else {"items": [], "total": 0}
    summaries = database.get_run_summaries(
        str(test_id), str(run_id), _core(), page=1, page_size=20
    ) if run["status"] == "COMPLETED" else {"items": [], "total": 0}
    documents = {"items": [], "total": 0}
    if corpora:
        documents = database.list_documents(
            str(test_id), str(corpora[0]["corpus_id"]), _core(),
            page=1, page_size=10,
        )
    return templates.TemplateResponse(request, "run.html", {
        "run": run,
        "corpora": corpora,
        "events": events,
        "trips": trips,
        "summaries": summaries,
        "documents": documents,
        "drivers": drivers,
        "test_id": str(test_id),
    })


@app.get("/documents/{document_id}", response_class=HTMLResponse)
def document_page(
    request: Request,
    document_id: UUID,
    test_id: UUID,
    corpus_id: UUID,
):
    response = get_document(test_id, corpus_id, document_id)
    return templates.TemplateResponse(request, "document.html", {
        "document": response["document"],
        "corpus": response["corpus"],
        "validity": response["validity"],
        "test_id": str(test_id),
    })


@app.post("/ui/active-analysis")
def activate_from_ui(
    test_id: UUID = Form(...),
    analysis_run_id: UUID = Form(...),
    corpus_id: UUID = Form(...),
):
    select_active_analysis(test_id, ActivateRequest(
        analysis_run_id=analysis_run_id,
        corpus_id=corpus_id,
    ))
    return RedirectResponse(f"/?test_id={test_id}", status_code=303)


@app.post("/ui/analysis-runs/{run_id}/cancel")
def cancel_from_ui(run_id: UUID, test_id: UUID = Form(...)):
    cancel_analysis_run(test_id, run_id)
    return RedirectResponse(
        f"/analysis-runs/{run_id}?test_id={test_id}",
        status_code=303,
    )
