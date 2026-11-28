from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import FastAPI, HTTPException, Request, Response, Query
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text

from components.shared.driver_identity import assign_synthetic_names
from routing.models import TruckRoutingConfig, Waypoint
from routing.presets import get_predefined_waypoints
from routing.snapshots import load_snapshot
from routing.valhalla_provider import ValhallaRoutingProvider
from simulation.configuration import effective_config_for_driver, validate_generation_config
from simulation.engine import SIMULATION_VERSION, SimulationEngine
from simulation.export import export_simulation_directory
from simulation.models import SimulationResult

from .core_client import CoreClient
from .database import database_ready, engine
from .settings import settings


APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parents[2]
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
templates.env.globals["core_public_url"] = settings.core_browser_url
templates.env.globals["generator_public_url"] = settings.generator_public_url
templates.env.globals["analyzer_public_url"] = settings.analyzer_public_url
templates.env.globals["rag_public_url"] = settings.rag_public_url


def readable_timestamp(value: str | datetime | None) -> str:
    if not value:
        return "Not available"
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


templates.env.filters["readable_timestamp"] = readable_timestamp
core = CoreClient()
executor = ThreadPoolExecutor(max_workers=settings.max_local_jobs, thread_name_prefix="generator")
active_jobs: set[str] = set()
active_lock = threading.Lock()
logger = logging.getLogger(__name__)


app = FastAPI(title="GPS Track RAG Generator API", version=settings.app_version)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


class GenerationFailure(Exception):
    def __init__(self, error_details: dict):
        self.error_details = error_details
        super().__init__(error_details["message"])


def simulation_validation_error(
    job_id: str,
    test_id: str,
    request_id: str,
    route_snapshot_id: str,
    engine_result: SimulationResult,
) -> dict:
    validation_errors = [
        issue.model_dump(mode="json")
        for issue in engine_result.validation.issues
    ]
    primary_issue_index = next(
        (
            index for index, issue in enumerate(engine_result.validation.issues)
            if issue.severity == "ERROR"
        ),
        None,
    )
    primary_issue = (
        engine_result.validation.issues[primary_issue_index]
        if primary_issue_index is not None
        else None
    )
    driver_index = None
    driver = None
    names = assign_synthetic_names(
        [candidate.driver_id for candidate in engine_result.drivers]
    )
    if primary_issue is not None and primary_issue.driver_id is not None:
        for index, candidate in enumerate(engine_result.drivers):
            if candidate.driver_id == primary_issue.driver_id:
                driver_index = index
                driver = candidate
                break

    details = {
        "stage": "GPS_SIMULATION",
        "job_id": job_id,
        "test_environment_id": test_id,
        "route_snapshot_id": route_snapshot_id,
        "route_snapshot_checksum": engine_result.route_snapshot_checksum,
        "validation_errors": validation_errors,
        "additional_validation_errors": [
            issue for index, issue in enumerate(validation_errors)
            if index != primary_issue_index
        ],
    }
    if primary_issue is not None:
        details["validation_rule"] = (
            primary_issue.violated_rule or primary_issue.code
        )
        details["validation_code"] = primary_issue.code
        details["validation_message"] = primary_issue.message
        if primary_issue.actual_duration_seconds is not None:
            details["actual_value"] = primary_issue.actual_duration_seconds
        if primary_issue.allowed_duration_seconds is not None:
            details["expected_or_allowed_value"] = primary_issue.allowed_duration_seconds
        timestamp = primary_issue.started_at or primary_issue.ended_at
        if timestamp is not None:
            details["simulation_timestamp"] = timestamp.isoformat()
        if primary_issue.driver_id is not None:
            details["synthetic_driver_id"] = str(primary_issue.driver_id)
    if driver is not None and driver_index is not None:
        details["driver_index"] = driver_index
        details["driver_display_name"] = " ".join(names[driver.driver_id])
        details["driving_profile"] = driver.profile

    message = (
        "Simulation validation rejected the generated dataset."
        if primary_issue is None
        else f"Simulation validation failed: {primary_issue.message}"
    )
    return {
        "code": "SIMULATION_VALIDATION_FAILED",
        "message": message,
        "details": details,
        "request_id": request_id,
    }


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def snapshot_for_route(route_id: str, truck: TruckRoutingConfig | None = None):
    names = {
        "short": PROJECT_ROOT / "docs/exports/short-enriched.json",
        "northern": PROJECT_ROOT / "docs/exports/northern.json",
        "southern": PROJECT_ROOT / "docs/exports/southern.json",
    }
    path = names.get(route_id)
    if path is not None and path.exists():
        snapshot = load_snapshot(path)
        if truck is not None and snapshot.truck_config != truck:
            return None
        return snapshot
    return None


def all_route_summaries():
    summaries = []
    for route_id, name in (
        ("short", "Short — Astana / Karaganda"),
        ("northern", "Northern"),
        ("southern", "Southern"),
        ("western", "Western"),
        ("full-kazakhstan", "Full Kazakhstan"),
    ):
        snapshot = snapshot_for_route(route_id)
        waypoints = []
        try:
            waypoints = [
                {"name": p.name, "latitude": p.latitude, "longitude": p.longitude}
                for p in get_predefined_waypoints(route_id)
            ] if route_id not in ("western", "full-kazakhstan") else []
        except KeyError:
            pass
        summaries.append({
            "id": route_id,
            "name": name,
            "waypoints": waypoints,
            "distance_meters": snapshot.total_distance_meters if snapshot else None,
            "snapshot_version": snapshot.snapshot_schema_version if snapshot else None,
            "cached": snapshot is not None,
            "available": snapshot is not None,
            "road_attribute_coverage": "enriched" if snapshot and snapshot.road_segments else "unavailable",
        })
    summaries[-2]["availability_reason"] = "Unavailable with the approved 11.5-tonne axle configuration"
    summaries[-1]["availability_reason"] = "Unavailable with the approved 11.5-tonne axle configuration"
    return summaries


def default_config(test_id: str):
    now = utcnow()
    return {
        "target_test_id": test_id,
        "start_at": now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
        "timezone": "Asia/Almaty",
        "driver_count": 1,
        "gps_sampling_interval_seconds": 60,
        "route": {"type": "PREDEFINED", "route_id": "short", "waypoints": []},
        "driving_profile": "MODERATE",
        "custom_profile": None,
        "profile_assignment": {
            "mode": "UNIFORM",
            "probabilities_percent": {
                "calm": 30,
                "moderate": 50,
                "aggressive": 20,
            },
        },
        "driving_rest_policy": {
            "max_continuous_driving_minutes": 270,
            "minimum_break_minutes": 45,
            "split_break_15_plus_30_minutes": False,
            "standard_daily_driving_minutes": 540,
            "extended_daily_driving_minutes": 600,
            "max_extended_days_per_week": 2,
            "weekly_driving_minutes": 3360,
            "two_week_driving_minutes": 5400,
            "regular_daily_rest_minutes": 660,
            "split_daily_rest_180_plus_540_minutes": False,
            "regular_weekly_rest_minutes": 2700,
            "allow_reduced_weekly_rest": False,
            "reduced_weekly_rest_minutes": 1440,
        },
        "speed_limits": {
            "motorway_kmh": 90,
            "divided_road_kmh": 80,
            "other_road_kmh": 70,
            "urban_kmh": 50,
        },
        "gps_failures": {
            "frequency_per_driving_hour": 0,
            "duration_seconds_min": 300,
            "duration_seconds_max": 900,
        },
        "speeding": {
            "frequency_per_driving_hour": 0,
            "duration_seconds_min": 300,
            "duration_seconds_max": 900,
            "magnitude_kmh": 10,
        },
        "positioning_error": {
            "horizontal_error_meters": 5,
            "include_stationary_variation": True,
        },
        "random_seed": 20260105,
        "finish_condition": {"type": "END_OF_ROUTE"},
        "generation_mode": "REPLACE",
        "driver_overrides": [],
    }


@app.get("/health/live")
async def health_live():
    return {"status": "LIVE", "timestamp": utcnow().isoformat()}


@app.get("/health/ready")
async def health_ready():
    core_ready = core.health()
    postgres_ready = database_ready()
    provider_ready = ValhallaRoutingProvider(settings.routing_endpoint).health_check()
    ready = core_ready and postgres_ready
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "ready": ready,
            "core_available": core_ready,
            "postgres_available": postgres_ready,
            "routing_provider_ready": provider_ready,
            "cached_routes_available": any(r["cached"] for r in all_route_summaries()),
        },
    )


@app.get("/api/v1/routes")
async def routes(limit: int = Query(20, ge=1, le=100)):
    items = all_route_summaries()[:limit]
    return {"items": items}


@app.get("/api/v1/routes/{route_id}/preview")
async def route_preview(route_id: str):
    snapshot = snapshot_for_route(route_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Route snapshot is unavailable."})
    downsample = snapshot.geometry[:: max(1, len(snapshot.geometry) // 500)]
    return {
        "route_id": route_id,
        "geometry": {
            "type": "LineString",
            "coordinates": [[p.longitude, p.latitude] for p in downsample],
        },
        "road_attributes": {"segment_count": len(snapshot.road_segments)},
        "provider": snapshot.provider.name,
        "distance_meters": snapshot.total_distance_meters,
        "waypoints": [p.model_dump(mode="json") for p in snapshot.waypoints],
        "snapshot_id": str(snapshot.snapshot_id),
        "content_checksum": snapshot.content_checksum,
        "truck_config": snapshot.truck_config.model_dump(mode="json"),
    }


@app.get("/api/v1/driving-profiles")
async def driving_profiles():
    return {"profiles": ["CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM"]}


@app.get("/api/v1/scenario-presets")
async def scenario_presets():
    return {"items": [
        {"id": "baseline", "name": "Baseline"},
        {"id": "gps-failures", "name": "GPS failures"},
        {"id": "speeding", "name": "Speeding"},
        {"id": "full-scenario", "name": "Full scenario"},
    ]}


@app.get("/api/v1/configuration/default")
async def configuration_default(target_test_id: str):
    try:
        core.get_test(target_test_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)})
    return default_config(target_test_id)


@app.post("/api/v1/configuration/validate")
async def configuration_validate(payload: dict):
    truck_payload = payload.pop("_truck", None)
    try:
        config = validate_generation_config(payload)
        if config.start_at > utcnow():
            raise ValueError("Historical simulation start timestamp cannot be in the future")
        truck = TruckRoutingConfig(
            gross_vehicle_weight_tonnes=float(truck_payload.get("gross_vehicle_weight_tonnes", 40)) if truck_payload else 40,
            height_meters=float(truck_payload.get("height_meters", 4)) if truck_payload else 4,
            width_meters=float(truck_payload.get("width_meters", 2.55)) if truck_payload else 2.55,
            length_meters=float(truck_payload.get("length_meters", 18.75)) if truck_payload else 18.75,
            axle_load_tonnes=float(truck_payload.get("axle_load_tonnes", 11.5)) if truck_payload else 11.5,
        )
        route_id = config.route.route_id if config.route.type == "PREDEFINED" else None
        if route_id:
            snapshot = snapshot_for_route(route_id, truck)
            if snapshot is None:
                raise ValueError("Route snapshot is unavailable for the selected route and truck configuration")
        return {"valid": True, "normalized_configuration": config.model_dump(mode="json"), "truck": truck.model_dump(mode="json")}
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": "VALIDATION_FAILED",
            "message": "Configuration validation failed.",
            "details": {"errors": [str(exc)]},
        })


def remap_append_ids(publication, job_id):
    if publication["mode"] != "APPEND":
        return publication
    mapping = {}
    remapped_users = []
    for index, user in enumerate(publication["users"]):
        old = user["id"]
        new = str(uuid5(NAMESPACE_URL, f"gps-track-rag.append/{job_id}/{index}/{old}"))
        mapping[old] = new
        remapped_users.append({**user, "id": new})
    for observation in publication["observations"]:
        observation["driver_id"] = mapping[observation["driver_id"]]
    for event in publication["ground_truth"]:
        event["driver_id"] = mapping[event["driver_id"]]
    for driver_statistics in publication.get("job_summary", {}).get("driver_statistics", []):
        driver_statistics["driver_id"] = mapping[driver_statistics["driver_id"]]
    publication["users"] = remapped_users
    return publication


def execute_job(
    job_id: str,
    test_id: str,
    generation_payload: dict,
    truck_payload: dict,
    worker_id: str,
    lease_token: str,
    request_id: str,
):
    stop_heartbeat = threading.Event()
    stage = "CONFIGURATION_VALIDATION"
    route_snapshot_id = None
    route_snapshot_checksum = None

    def heartbeat_loop():
        while not stop_heartbeat.wait(settings.heartbeat_interval_seconds):
            try:
                core.heartbeat(job_id, worker_id, lease_token)
            except Exception:
                stop_heartbeat.set()

    heartbeat_thread = threading.Thread(target=heartbeat_loop, daemon=True)
    heartbeat_thread.start()
    try:
        core.start_job(job_id, worker_id, lease_token)
        core.progress(job_id, worker_id, lease_token, 5, {"stage": "CONFIGURATION_VALIDATION"})

        stage = "ROUTE_PREPARATION"
        truck = TruckRoutingConfig.model_validate(truck_payload)
        route_payload = generation_payload["route"]
        snapshot = None
        if route_payload["type"] == "PREDEFINED":
            snapshot = snapshot_for_route(route_payload["route_id"], truck)
        if snapshot is None:
            raise ValueError("A valid cached route snapshot is required")
        route_snapshot_id = str(snapshot.snapshot_id)
        route_snapshot_checksum = snapshot.content_checksum

        core.progress(job_id, worker_id, lease_token, 15, {"stage": "ROUTE_PREPARATION", "route_snapshot_id": str(snapshot.snapshot_id)})
        config = validate_generation_config(generation_payload)
        staging = Path(settings.staging_dir) / job_id
        staging.mkdir(parents=True, exist_ok=True)

        def cancellation_check():
            try:
                current = core.get_job(job_id)
                return current["status"] in ("CANCELLING", "CANCELLED") or current["cancellation_requested"]
            except Exception:
                return True

        def progress_callback(completed, total, driver_result):
            overall = 15 + int(70 * completed / max(total, 1))
            core.progress(job_id, worker_id, lease_token, overall, {
                "stage": "GPS_SIMULATION",
                "completed_driver_count": completed,
                "current_driver": str(driver_result.driver_id),
                "observation_count": len(driver_result.observations),
            })

        core.progress(job_id, worker_id, lease_token, 20, {"stage": "GPS_SIMULATION"})
        stage = "GPS_SIMULATION"
        engine_result = SimulationEngine(config, snapshot).simulate(
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
        )
        synthetic_names = assign_synthetic_names(
            [driver.driver_id for driver in engine_result.drivers]
        )
        if engine_result.completion_status != "COMPLETED":
            incomplete_drivers = [
                {
                    "synthetic_driver_id": str(driver.driver_id),
                    "driver_index": index,
                    "driver_display_name": " ".join(synthetic_names[driver.driver_id]),
                    "driving_profile": driver.profile,
                }
                for index, driver in enumerate(engine_result.drivers)
                if not driver.completed
            ]
            raise GenerationFailure({
                "code": "SIMULATION_INCOMPLETE",
                "message": "Simulation did not complete every requested driver route.",
                "details": {
                    "stage": stage,
                    "job_id": job_id,
                    "test_environment_id": test_id,
                    "route_snapshot_id": route_snapshot_id,
                    "route_snapshot_checksum": route_snapshot_checksum,
                    "requested_driver_count": config.driver_count,
                    "completed_driver_count": sum(
                        driver.completed for driver in engine_result.drivers
                    ),
                    "incomplete_drivers": incomplete_drivers,
                },
                "request_id": request_id,
            })
        if not engine_result.validation.valid:
            raise GenerationFailure(simulation_validation_error(
                job_id,
                test_id,
                request_id,
                route_snapshot_id,
                engine_result,
            ))

        stage = "DATASET_STAGING"
        core.progress(job_id, worker_id, lease_token, 88, {"stage": "DATASET_STAGING"})
        export_simulation_directory(engine_result, staging)

        stage = "DATASET_VALIDATION"
        core.progress(job_id, worker_id, lease_token, 92, {"stage": "DATASET_VALIDATION"})
        users = [
            {
                "id": str(driver.driver_id),
                "first_name": synthetic_names[driver.driver_id][0],
                "last_name": synthetic_names[driver.driver_id][1],
                "display_name": " ".join(synthetic_names[driver.driver_id]),
            }
            for driver in engine_result.drivers
        ]
        observations = [
            {
                "driver_id": str(observation.driver_id),
                "recorded_at": observation.recorded_at.isoformat(),
                "latitude": observation.latitude,
                "longitude": observation.longitude,
            }
            for observation in engine_result.iter_observations()
        ]
        ground_truth = [
            {
                "id": str(event.id),
                "driver_id": str(event.driver_id),
                "event_type": event.event_type,
                "started_at": event.started_at.isoformat(),
                "ended_at": event.ended_at.isoformat() if event.ended_at else None,
                "attributes": event.attributes,
            }
            for event in engine_result.iter_ground_truth()
        ]

        run_id = str(uuid5(NAMESPACE_URL, f"gps-track-rag.run/{job_id}/{snapshot.content_checksum}/{config.random_seed}"))
        revision = 1
        snapshot_payload = snapshot.model_dump(mode="json")
        publication = {
            "mode": config.generation_mode,
            "users": users,
            "observations": observations,
            "ground_truth": ground_truth,
            "route_snapshots": [{
                "id": str(snapshot.snapshot_id),
                "provider": snapshot.provider.name,
                "provider_request": snapshot_payload["provider"],
                "provider_response_hash": snapshot.content_checksum,
                "geometry_geojson": {"type": "LineString", "coordinates": [[p["longitude"], p["latitude"]] for p in snapshot_payload["geometry"]]},
                "road_attributes": {
                    "snapshot_schema_version": snapshot.snapshot_schema_version,
                    "road_segment_count": len(snapshot.road_segments),
                    "truck_config": snapshot.truck_config.model_dump(mode="json"),
                },
                "created_at": snapshot.created_at.isoformat(),
            }],
            "generation_run": {
                "id": run_id,
                "seed": config.random_seed,
                "generator_version": "1.0.0",
                "configuration_version": "generation-config/1",
                "configuration": {
                    "simulation_version": SIMULATION_VERSION,
                    "route_snapshot_checksum": snapshot.content_checksum,
                    "effective_configuration": config.model_dump(mode="json"),
                    "effective_driver_configuration": [
                        {
                            "driver_id": str(driver.driver_id),
                            "profile": driver.profile,
                            "configuration": effective_config_for_driver(
                                config, index
                            ).model_dump(mode="json"),
                        }
                        for index, driver in enumerate(engine_result.drivers)
                    ],
                    "truck": truck.model_dump(mode="json"),
                    "warnings": [
                        "Driving/rest rules are educational simulation constraints, not certified legal compliance.",
                        "The simulator materializes observations; iterators wrap materialized tuples.",
                        "City classification remains heuristic.",
                    ],
                },
                "route_snapshot_ids": [str(snapshot.snapshot_id)],
                "started_at": utcnow().isoformat(),
                "finished_at": utcnow().isoformat(),
            },
        }
        publication["job_summary"] = {
            "route_distance_meters": snapshot.total_distance_meters,
            "historical_start_at": engine_result.start_at.isoformat(),
            "historical_end_at": engine_result.end_at.isoformat(),
            "simulation_version": engine_result.simulation_version,
            "route_snapshot_checksum": snapshot.content_checksum,
            "validation": engine_result.validation.model_dump(mode="json"),
            "driver_statistics": [
                {
                    "driver_id": publication["users"][index]["id"],
                    "profile": driver.profile,
                    "start_at": driver.start_at.isoformat(),
                    "end_at": driver.end_at.isoformat(),
                    "completed": driver.completed,
                    "observation_count": len(driver.observations),
                    "elapsed_seconds": driver.statistics.elapsed_seconds,
                }
                for index, driver in enumerate(engine_result.drivers)
            ],
            "warnings": publication["generation_run"]["configuration"]["warnings"],
        }
        publication = remap_append_ids(publication, job_id)

        stage = "DATASET_PUBLICATION"
        core.progress(job_id, worker_id, lease_token, 96, {"stage": stage})
        core.publish(test_id, job_id, worker_id, lease_token, config.generation_mode, publication)
    except InterruptedError:
        try:
            core.cancel_confirm(job_id, worker_id, lease_token)
        except Exception:
            logger.exception("Could not confirm cancellation for generation job %s", job_id)
    except GenerationFailure as exc:
        error = exc.error_details
        logger.error(
            "Generation job %s failed at %s: %s",
            job_id,
            stage,
            error["message"],
        )
        try:
            core.fail(job_id, worker_id, lease_token, error)
        except Exception:
            logger.exception("Could not report failure for generation job %s", job_id)
    except Exception as exc:
        logger.exception("Generation job %s failed during %s", job_id, stage)
        failure_details = {
            "stage": stage,
            "job_id": job_id,
            "test_environment_id": test_id,
            "reason": str(exc),
            "error_type": type(exc).__name__,
        }
        if route_snapshot_id is not None:
            failure_details["route_snapshot_id"] = route_snapshot_id
        if route_snapshot_checksum is not None:
            failure_details["route_snapshot_checksum"] = route_snapshot_checksum
        error = {
            "code": "GENERATION_FAILED",
            "message": f"Generation failed during {stage.lower().replace('_', ' ')}.",
            "details": failure_details,
            "request_id": request_id,
        }
        try:
            core.fail(job_id, worker_id, lease_token, error)
        except Exception:
            logger.exception("Could not report failure for generation job %s", job_id)
    finally:
        stop_heartbeat.set()
        with active_lock:
            active_jobs.discard(job_id)
        staging = Path(settings.staging_dir) / job_id
        if staging.exists():
            for path in sorted(staging.rglob("*"), reverse=True):
                try:
                    if path.is_file():
                        path.unlink()
                    elif path.is_dir():
                        path.rmdir()
                except Exception:
                    logger.exception("Could not clean staging path %s", path)
            try:
                staging.rmdir()
            except Exception:
                logger.exception("Could not remove staging directory %s", staging)


@app.post("/api/v1/generation/jobs", status_code=202)
async def create_generation_job(
    payload: dict,
    request: Request,
    response: Response,
):
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    response.headers["X-Request-ID"] = request_id
    generation_payload = payload.get("generation", payload)
    truck_payload = payload.get("truck", payload.pop("_truck", {}))
    try:
        test_id = generation_payload["target_test_id"]
        test = core.get_test(test_id)
        if test["status"] not in ("EMPTY", "READY"):
            raise HTTPException(status_code=422, detail={
                "code": "STATE_CONFLICT",
                "message": f"Test environment status {test['status']} does not allow generation.",
            })
        config = validate_generation_config(generation_payload)
        truck = TruckRoutingConfig.model_validate(truck_payload or {})
        if config.route.type == "PREDEFINED":
            snapshot = snapshot_for_route(config.route.route_id, truck)
            if snapshot is None:
                raise HTTPException(status_code=422, detail={
                    "code": "VALIDATION_FAILED",
                    "message": "The selected route is unavailable for this truck configuration.",
                })
        with active_lock:
            if len(active_jobs) >= settings.max_local_jobs:
                raise HTTPException(status_code=409, detail={
                    "code": "STATE_CONFLICT",
                    "message": "This Generator instance is at capacity.",
                })
        job = core.create_job(test_id, "GPS_DATASET_GENERATION", {
            "generation": config.model_dump(mode="json"),
            "truck": truck.model_dump(mode="json"),
        })
        job_id = job["id"]
        with active_lock:
            active_jobs.add(job_id)
        executor.submit(
            execute_job,
            job_id,
            test_id,
            config.model_dump(mode="json"),
            truck.model_dump(mode="json"),
            job["worker_id"],
            job["lease_token"],
            request_id,
        )
        return job
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": "VALIDATION_FAILED",
            "message": str(exc),
        })


@app.get("/api/v1/generation/jobs/{job_id}")
async def get_generation_job(job_id: str):
    try:
        return core.get_job(job_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)})


@app.post("/api/v1/generation/jobs/{job_id}/cancel", status_code=202)
async def cancel_generation_job(job_id: str):
    try:
        return core.cancel(job_id)
    except Exception as exc:
        raise HTTPException(status_code=409, detail={"code": "STATE_CONFLICT", "message": str(exc)})


@app.get("/api/v1/generation/jobs/{job_id}/result")
async def get_generation_result(job_id: str):
    job = core.get_job(job_id)
    if job["status"] != "COMPLETED":
        raise HTTPException(status_code=409, detail={"code": "STATE_CONFLICT", "message": "Generation job is not completed."})
    return job.get("result") or {}


@app.get("/api/v1/generation/jobs/{job_id}/gps")
async def get_generated_gps(job_id: str, driver_id: str, limit: int = Query(500, ge=1, le=5000)):
    job = core.get_job(job_id)
    if job["status"] != "COMPLETED":
        raise HTTPException(status_code=409, detail={"code": "STATE_CONFLICT", "message": "Generation job is not completed."})
    test = core.get_test(job["test_id"])
    schema = test["schema_name"]
    if not schema.startswith("test_"):
        raise HTTPException(status_code=500, detail={"code": "INFRASTRUCTURE_UNAVAILABLE", "message": "Invalid test schema."})
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(f'''
                SELECT recorded_at,latitude,longitude
                FROM "{schema}".location_history
                WHERE driver_id=:driver_id
                ORDER BY recorded_at
                LIMIT :limit
            '''), {"driver_id": driver_id, "limit": limit}).all()
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"code": "INFRASTRUCTURE_UNAVAILABLE", "message": str(exc)})
    return {
        "items": [
            {
                "recorded_at": row.recorded_at.isoformat(),
                "latitude": row.latitude,
                "longitude": row.longitude,
            }
            for row in rows
        ],
        "display_limit": limit,
    }


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, test_id: str | None = None):
    tests = []
    try:
        test_items = core.list_tests()["items"]
        for test in test_items:
            stats = core.get_statistics(test["id"])
            tests.append({**test, "counts": stats["counts"]})
    except Exception:
        pass
    try:
        jobs = core._request("GET", "/api/v1/jobs", params={"limit": 20}).json()["items"]
    except Exception:
        jobs = []
    test_names = {str(test["id"]): test["name"] for test in tests}
    for job in jobs:
        job["test_name"] = test_names.get(str(job["test_id"]), "Dataset not in current list")
    provider_ready = ValhallaRoutingProvider(settings.routing_endpoint).health_check()
    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "tests": tests,
        "core_ready": core.health(),
        "postgres_ready": database_ready(),
        "routing_ready": provider_ready,
        "routes": all_route_summaries(),
        "jobs": jobs,
        "version": settings.app_version,
        "selected_test_id": test_id,
    })


@app.get("/generation/{job_id}", response_class=HTMLResponse)
async def job_page(request: Request, job_id: str):
    job = core.get_job(job_id)
    test = core.get_test(job["test_id"])
    return templates.TemplateResponse("job.html", {
        "request": request,
        "job": job,
        "test": test,
        "selected_test_id": job["test_id"],
    })


@app.get("/ui/jobs/{job_id}", response_class=HTMLResponse)
async def job_fragment(request: Request, job_id: str):
    job = core.get_job(job_id)
    test = core.get_test(job["test_id"])
    return templates.TemplateResponse("job_fragment.html", {
        "request": request,
        "job": job,
        "test": test,
    })
