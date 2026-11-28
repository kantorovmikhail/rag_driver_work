import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Depends, Query, Request, HTTPException, Form
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .config import settings
from .database import engine
from .errors import ApiError, api_error_handler
from .lifecycle import initialize, utcnow, recover_stale_jobs
from .schemas import (
    CreateTestRequest, CreateJobRequest, ProgressUpdate, HeartbeatRequest,
    WorkerRequest, PublishDatasetRequest, RegisterAnalysisRunRequest,
    PublishAnalysisRunRequest, FinishAnalysisRunRequest, ActivateAnalysisRequest,
    RegisterEmbeddingRunRequest, PublishEmbeddingRunRequest, FinishEmbeddingRunRequest,
)
from .services import (
    create_test, list_tests, get_test, get_test_statistics, delete_test,
    create_job, get_job, list_jobs, heartbeat_job, update_progress, cancel_job,
    start_job, finish_job, publish_dataset, get_driver_directory,
    get_gps_drivers, get_gps_tracks, register_analysis_run,
    publish_analysis_run, finish_analysis_run, activate_analysis_selection,
    register_embedding_run, publish_embedding_run, finish_embedding_run,
)


APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
templates.env.globals["core_public_url"] = settings.core_public_url
templates.env.globals["generator_public_url"] = settings.generator_public_url
templates.env.globals["analyzer_public_url"] = settings.analyzer_public_url
templates.env.globals["rag_public_url"] = settings.rag_public_url
app_static = StaticFiles(directory=str(APP_DIR / "static"))


def add_job_durations(jobs):
    now = datetime.now(timezone.utc)
    for job in jobs:
        start = job.get("started_at")
        end = job.get("finished_at") or now.isoformat()
        if not start:
            job["duration"] = "—"
            continue
        started_at = datetime.fromisoformat(start.replace("Z", "+00:00"))
        ended_at = datetime.fromisoformat(end.replace("Z", "+00:00"))
        seconds = max(0, int((ended_at - started_at).total_seconds()))
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        job["duration"] = f"{hours}h {minutes}m" if hours else f"{minutes}m {seconds}s" if minutes else f"{seconds}s"
    return jobs


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = initialize()
    app.state.infrastructure = result

    async def stale_job_worker():
        while True:
            await asyncio.sleep(settings.stale_job_scan_seconds)
            try:
                recover_stale_jobs()
            except Exception:
                pass

    task = asyncio.create_task(stale_job_worker())
    yield
    task.cancel()


app = FastAPI(
    title="GPS Track RAG Core API",
    version=settings.app_version,
    description="Control plane for test environments, jobs, locks, and migration state.",
    lifespan=lifespan,
)
app.mount("/static", app_static, name="static")
app.add_exception_handler(ApiError, api_error_handler)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={
        "code": "VALIDATION_FAILED",
        "message": "Request validation failed.",
        "details": exc.errors(),
        "request_id": request.headers.get("x-request-id"),
    })


@app.get("/health/live")
async def health_live():
    return {"status": "LIVE", "timestamp": utcnow().isoformat()}


@app.get("/health/ready")
async def health_ready(request: Request):
    infra = getattr(request.app.state, "infrastructure", {"ready": False, "state": "INITIALIZING"})
    if not infra.get("ready"):
        raise ApiError(503, "INFRASTRUCTURE_UNAVAILABLE", "Core is not ready.", infra)
    return {
        "ready": True,
        "database": True,
        "migrations": True,
        "extension_status": {"vector": True},
    }


@app.get("/api/v1/infrastructure/status")
async def infrastructure_status(request: Request):
    infra = getattr(request.app.state, "infrastructure", {"ready": False, "state": "INITIALIZING"})
    return {
        "state": infra["state"],
        "postgres_ready": infra.get("postgres_ready", False),
        "migrations": {"core": "ready" if infra.get("migrations") else "unavailable"},
        "checked_at": utcnow().isoformat(),
    }


@app.get("/api/v1/tests")
async def api_list_tests(status: str | None = None, limit: int = Query(20, ge=1, le=100), cursor: str | None = None):
    return list_tests(status=status, limit=limit, cursor=cursor)


@app.post("/api/v1/tests", status_code=202)
async def api_create_test(payload: CreateTestRequest):
    return create_test(payload.name, payload.description)


@app.get("/api/v1/tests/{test_id}")
async def api_get_test(test_id: str):
    return get_test(test_id)


@app.get("/api/v1/tests/{test_id}/statistics")
async def api_test_statistics(test_id: str):
    return get_test_statistics(test_id)


@app.get("/api/v1/tests/{test_id}/gps/drivers")
async def api_gps_drivers(test_id: str):
    return get_gps_drivers(test_id)


@app.get("/api/v1/tests/{test_id}/drivers")
async def api_driver_directory(test_id: str):
    return get_driver_directory(test_id)


@app.get("/api/v1/tests/{test_id}/gps/tracks")
async def api_gps_tracks(
    test_id: str,
    driver_id: list[str] = Query(..., min_length=1),
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    dataset_revision: int | None = Query(None, ge=0),
    max_points_per_driver: int = Query(1000, ge=100, le=2000),
):
    return get_gps_tracks(
        test_id,
        driver_id,
        start_at,
        end_at,
        dataset_revision,
        max_points_per_driver,
    )


@app.delete("/api/v1/tests/{test_id}", status_code=202)
async def api_delete_test(test_id: str, confirmation: bool = Query(...)):
    return delete_test(test_id, confirmation)


@app.post("/api/v1/jobs", status_code=201)
async def api_create_job(payload: CreateJobRequest):
    return create_job(payload.test_id, payload.component, payload.job_type, payload.configuration)


@app.get("/api/v1/jobs")
async def api_list_jobs(test_id: str | None = None, status: str | None = None, limit: int = Query(20, ge=1, le=100)):
    return list_jobs(test_id=test_id, status=status, limit=limit)


@app.get("/api/v1/jobs/{job_id}")
async def api_get_job(job_id: str):
    return get_job(job_id)


@app.post("/api/v1/jobs/{job_id}/start")
async def api_start_job(job_id: str, payload: WorkerRequest):
    return start_job(job_id, payload.worker_id, payload.lease_token)


@app.post("/api/v1/jobs/{job_id}/progress")
async def api_update_progress(job_id: str, payload: ProgressUpdate):
    return update_progress(job_id, payload.worker_id, payload.lease_token, payload.progress, payload.result, payload.error_details)


@app.post("/api/v1/jobs/{job_id}/heartbeat")
async def api_heartbeat(job_id: str, payload: HeartbeatRequest):
    return heartbeat_job(job_id, payload.worker_id, payload.lease_token)


@app.post("/api/v1/jobs/{job_id}/cancel", status_code=202)
async def api_cancel_job(job_id: str):
    return cancel_job(job_id)


@app.post("/api/v1/jobs/{job_id}/complete")
async def api_complete_job(job_id: str, payload: WorkerRequest):
    return finish_job(job_id, payload.worker_id, payload.lease_token, "COMPLETED", payload.result)


@app.post("/api/v1/jobs/{job_id}/fail")
async def api_fail_job(job_id: str, payload: WorkerRequest):
    return finish_job(job_id, payload.worker_id, payload.lease_token, "FAILED", error_details=payload.error_details)


@app.post("/api/v1/jobs/{job_id}/cancel-confirm")
async def api_cancel_confirm_job(job_id: str, payload: WorkerRequest):
    return finish_job(job_id, payload.worker_id, payload.lease_token, "CANCELLED")


@app.post("/api/v1/tests/{test_id}/jobs/{job_id}/publish")
async def api_publish_dataset(test_id: str, job_id: str, payload: PublishDatasetRequest):
    return publish_dataset(
        test_id,
        job_id,
        payload.worker_id,
        payload.lease_token,
        payload.mode,
        payload.publication,
    )


@app.post("/api/v1/tests/{test_id}/analysis-runs/register", status_code=201)
async def api_register_analysis_run(test_id: str, payload: RegisterAnalysisRunRequest):
    return register_analysis_run(
        test_id,
        payload.job_id,
        payload.worker_id,
        payload.lease_token,
        payload.analysis_run_id,
        payload.configuration,
    )


@app.post("/api/v1/tests/{test_id}/jobs/{job_id}/publish-analysis/{run_id}")
async def api_publish_analysis_run(
    test_id: str,
    job_id: str,
    run_id: str,
    payload: PublishAnalysisRunRequest,
):
    return publish_analysis_run(
        test_id,
        job_id,
        payload.worker_id,
        payload.lease_token,
        run_id,
        payload.publication,
    )


@app.post("/api/v1/tests/{test_id}/analysis-runs/{run_id}/finish")
async def api_finish_analysis_run(
    test_id: str,
    run_id: str,
    payload: FinishAnalysisRunRequest,
):
    return finish_analysis_run(
        test_id,
        payload.job_id,
        payload.worker_id,
        payload.lease_token,
        run_id,
        payload.status,
        payload.error_details,
    )


@app.post("/api/v1/tests/{test_id}/active-analysis")
async def api_activate_analysis(test_id: str, payload: ActivateAnalysisRequest):
    return activate_analysis_selection(test_id, payload.analysis_run_id, payload.corpus_id)


@app.post("/api/v1/tests/{test_id}/embedding-runs/register", status_code=201)
async def api_register_embedding_run(test_id: str, payload: RegisterEmbeddingRunRequest):
    return register_embedding_run(
        test_id,
        payload.job_id,
        payload.worker_id,
        payload.lease_token,
        payload.embedding_run_id,
        payload.corpus_id,
        payload.configuration,
    )


@app.post("/api/v1/tests/{test_id}/jobs/{job_id}/publish-embedding/{run_id}")
async def api_publish_embedding_run(
    test_id: str,
    job_id: str,
    run_id: str,
    payload: PublishEmbeddingRunRequest,
):
    return publish_embedding_run(
        test_id,
        job_id,
        payload.worker_id,
        payload.lease_token,
        run_id,
        payload.embedding_index_id,
    )


@app.post("/api/v1/tests/{test_id}/embedding-runs/{run_id}/finish")
async def api_finish_embedding_run(
    test_id: str,
    run_id: str,
    payload: FinishEmbeddingRunRequest,
):
    return finish_embedding_run(
        test_id,
        payload.job_id,
        payload.worker_id,
        payload.lease_token,
        run_id,
        payload.status,
        payload.error_details,
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=5, le=100), status: str | None = None, notice: str | None = None):
    infra = getattr(request.app.state, "infrastructure", {"ready": False, "state": "INITIALIZING"})
    test_page = list_tests(status=status, page=page, page_size=page_size)
    tests = []
    for test in test_page["items"]:
        stats = get_test_statistics(test["id"])
        test = dict(test)
        test["drivers"] = stats["counts"]["users"]
        test["observations"] = stats["counts"]["observations"]
        tests.append(test)
    jobs = list_jobs(limit=100)["items"]
    active_count = sum(1 for job in jobs if job["status"] in ("PENDING", "RUNNING", "CANCELLING"))
    total_tests = test_page["total"]
    test_page["selected_status"] = status
    test_page["items"] = tests
    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "infra": infra,
        "test_page": test_page,
        "tests": tests,
        "total_tests": total_tests,
        "active_count": active_count,
        "version": settings.app_version,
        "notice": notice,
    })


@app.get("/ui/tests/table", response_class=HTMLResponse)
async def ui_tests_table(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=5, le=100), status: str | None = None):
    test_page = list_tests(status=status, page=page, page_size=page_size)
    if test_page["page"] > test_page["pages"]:
        test_page = list_tests(status=status, page=test_page["pages"], page_size=page_size)
    tests = []
    for test in test_page["items"]:
        stats = get_test_statistics(test["id"])
        test = dict(test)
        test["drivers"] = stats["counts"]["users"]
        test["observations"] = stats["counts"]["observations"]
        tests.append(test)
    test_page["selected_status"] = status
    test_page["items"] = tests
    return templates.TemplateResponse("fragments/test-table.html", {
        "request": request,
        "test_page": test_page,
        "tests": tests,
        "total_tests": test_page["total"],
    })


@app.get("/tests/{test_id}", response_class=HTMLResponse)
async def test_details(request: Request, test_id: str, tab: str = "active", component: str | None = None, job_status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(10, ge=5, le=100)):
    test = get_test(test_id)
    stats = get_test_statistics(test_id)
    active_jobs = add_job_durations(list_jobs(test_id=test_id, limit=100, group="active")["items"])
    history_page = list_jobs(test_id=test_id, status=job_status, component=component, page=page, page_size=page_size, group="history")
    if page > history_page["pages"]:
        history_page = list_jobs(test_id=test_id, status=job_status, component=component, page=history_page["pages"], page_size=page_size, group="history")
    history = add_job_durations(history_page["items"])
    migration_status = "001"
    with engine.connect() as conn:
        row = conn.execute(text(
            f'Select count(*) from "{test["schema_name"]}".schema_migrations'
        )).scalar_one()
        migration_status = "Ready" if row > 0 else "Unavailable"
    return templates.TemplateResponse("test-details.html", {
        "request": request,
        "test": test,
        "stats": stats,
        "active_jobs": active_jobs,
        "history": history,
        "history_page": history_page,
        "tab": tab,
        "component": component,
        "job_status": job_status,
        "migration_status": migration_status,
        "infra": getattr(request.app.state, "infrastructure", {"ready": False, "state": "INITIALIZING"}),
        "version": settings.app_version,
    })


@app.get("/ui/tests/{test_id}/jobs", response_class=HTMLResponse)
async def ui_test_jobs(request: Request, test_id: str, tab: str = "active", component: str | None = None, job_status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(10, ge=5, le=100)):
    test = get_test(test_id)
    active_jobs = add_job_durations(list_jobs(test_id=test_id, limit=100, group="active")["items"])
    history_page = list_jobs(test_id=test_id, status=job_status, component=component, page=page, page_size=page_size, group="history")
    if page > history_page["pages"]:
        history_page = list_jobs(test_id=test_id, status=job_status, component=component, page=history_page["pages"], page_size=page_size, group="history")
    return templates.TemplateResponse("fragments/test-jobs.html", {
        "request": request,
        "test": test,
        "active_jobs": active_jobs,
        "history": add_job_durations(history_page["items"]),
        "history_page": history_page,
        "tab": tab,
        "component": component,
        "job_status": job_status,
    })


@app.post("/ui/tests", response_class=HTMLResponse)
async def ui_create_test(request: Request, name: str = Form(...), description: str = Form(""), page_size: int = Form(20)):
    try:
        test = create_test(name or "", description)
        message = f"Test {test['name']} created."
        test_page = list_tests(page=1, page_size=page_size)
        tests = []
        for item in test_page["items"]:
            stats = get_test_statistics(item["id"])
            item = dict(item)
            item["drivers"] = stats["counts"]["users"]
            item["observations"] = stats["counts"]["observations"]
            tests.append(item)
        test_page["items"] = tests
        test_page["selected_status"] = None
        response = templates.TemplateResponse("fragments/operation-result.html", {
            "request": request,
            "message": message,
            "ok": True,
            "create_form": True,
            "test_page": test_page,
            "tests": tests,
            "total_tests": test_page["total"],
            "clear_form": True,
        })
        response.headers["HX-Trigger"] = "testsChanged"
        return response
    except ApiError as exc:
        response = templates.TemplateResponse("fragments/operation-result.html", {
            "request": request,
            "message": exc.message,
            "ok": False,
            "create_form": True,
            "name_error": exc.message,
            "clear_form": False,
        })
        response.status_code = exc.status_code
        return response


@app.post("/ui/tests/{test_id}/delete", response_class=HTMLResponse)
async def ui_delete_test(request: Request, test_id: str, page: int = Form(1), page_size: int = Form(20), redirect: bool = Form(False)):
    try:
        delete_test(test_id, True)
        test_page = list_tests(page=page, page_size=page_size)
        if test_page["page"] > test_page["pages"]:
            test_page = list_tests(page=test_page["pages"], page_size=page_size)
        tests = []
        for item in test_page["items"]:
            stats = get_test_statistics(item["id"])
            item = dict(item)
            item["drivers"] = stats["counts"]["users"]
            item["observations"] = stats["counts"]["observations"]
            tests.append(item)
        test_page["items"] = tests
        test_page["selected_status"] = None
        if redirect:
            response = HTMLResponse(status_code=200)
            response.headers["HX-Redirect"] = "/?notice=deleted"
            response.headers["HX-Trigger"] = "testDeleted"
            return response
        response = templates.TemplateResponse("fragments/operation-result.html", {
            "request": request,
            "message": "Test deleted.",
            "ok": True,
            "test_page": test_page,
            "tests": tests,
            "total_tests": test_page["total"],
        })
        response.headers["HX-Trigger"] = "testsChanged"
        return response
    except ApiError as exc:
        response = templates.TemplateResponse("fragments/operation-result.html", {
            "request": request,
            "message": exc.message,
            "ok": False,
        })
        response.status_code = exc.status_code
        return response


@app.post("/ui/jobs/{job_id}/cancel", response_class=HTMLResponse)
async def ui_cancel_job(request: Request, job_id: str):
    try:
        cancel_job(job_id)
        return templates.TemplateResponse("partial.html", {"request": request, "message": "Cancellation requested.", "ok": True})
    except ApiError as exc:
        return templates.TemplateResponse("partial.html", {"request": request, "message": exc.message, "ok": False})
