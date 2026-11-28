from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

from engine.configuration import AnalysisConfig
from engine.geography import (
    OSMAdministrativeBoundaryIndex,
    OSMSettlementIndex,
    OSMWayTagLookup,
    ValhallaTraceAttributesProvider,
    enrich_geography,
    sha256_file,
)
from engine.models import AnalysisContext, GPSObservation
from engine.pipeline import AnalysisEngine
from engine.semantic import (
    enrich_analysis_result,
    resolve_chunking_strategy,
    snapshot_driver_directory,
)
from engine.temporal import build_temporal_summaries
from engine.version import ANALYZER_VERSION

from .config import settings
from .core_client import CoreClient, CoreRequestError
from .database import authorized_test_schema, load_raw_observations


logger = logging.getLogger(__name__)


class AnalysisCancelled(Exception):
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
            raise RuntimeError(f"Core heartbeat failed: {self.error}") from self.error

    def _run(self) -> None:
        while not self.stop_event.wait(settings.heartbeat_interval_seconds):
            try:
                self.client.heartbeat(
                    self.job["id"], self.job["worker_id"], self.job["lease_token"]
                )
            except Exception as error:
                self.error = error
                logger.exception("Analyzer heartbeat failed for Core job %s", self.job["id"])
                self.stop_event.set()


def _jsonable(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "value"):
        return value.value
    return value


def _stable_hash(payload: Any) -> str:
    canonical = json.dumps(
        _jsonable(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _progress(
    client: CoreClient,
    job: dict[str, Any],
    run_id: str,
    percentage: float,
    stage: str,
    **details: Any,
) -> None:
    client.progress(
        job["id"],
        job["worker_id"],
        job["lease_token"],
        percentage,
        {"analysis_run_id": run_id, "stage": stage, **details},
    )


def _check_cancelled(client: CoreClient, job: dict[str, Any]) -> None:
    current = client.get_job(job["id"])
    if current.get("cancellation_requested") or current.get("status") == "CANCELLING":
        raise AnalysisCancelled("Analysis cancellation was requested.")


def _geographic_results(
    result: Any,
    observations: list[dict[str, Any]],
    request_configuration: dict[str, Any],
) -> tuple[Any | None, list[dict[str, str]], dict[str, Any]]:
    enabled = bool(request_configuration.get(
        "enabled", settings.geographic_enrichment_enabled
    ))
    required = bool(request_configuration.get(
        "required", settings.geographic_enrichment_required
    ))
    options = {
        "enabled": enabled,
        "required": required,
        "valhalla_url": settings.valhalla_url,
        "osm_pbf_path": str(settings.osm_pbf_path),
        "osm_way_index_path": str(settings.osm_way_index_path),
    }
    if not enabled:
        return None, [], options
    try:
        pbf_path = settings.osm_pbf_path
        way_index_path = settings.osm_way_index_path
        if not pbf_path.is_file():
            raise FileNotFoundError(f"Configured OSM PBF is unavailable: {pbf_path}")
        if not way_index_path.is_file():
            raise FileNotFoundError(f"Configured OSM way index is unavailable: {way_index_path}")
        pbf_checksum = sha256_file(pbf_path)
        cache = settings.geographic_cache_dir
        provider = ValhallaTraceAttributesProvider(
            settings.valhalla_url,
            map_checksum=pbf_checksum,
            cache_directory=cache / "trace-attributes",
        )
        try:
            settlements = OSMSettlementIndex(
                pbf_path,
                cache / "settlements-v1.sqlite",
                pbf_checksum=pbf_checksum,
            )
            settlement_error = None
        except (OSError, RuntimeError, ValueError) as error:
            settlements = None
            settlement_error = str(error)
        boundaries = None
        boundary_error = None
        if settlements is not None:
            try:
                boundaries = OSMAdministrativeBoundaryIndex(
                    pbf_path,
                    cache / "administrative-boundaries-v1.sqlite",
                    settlements,
                    pbf_checksum=pbf_checksum,
                )
            except (OSError, RuntimeError, ValueError) as error:
                boundary_error = str(error)
        if settlements is None:
            from engine.geography import EmptySettlementIndex
            settlements = EmptySettlementIndex()
        geography = enrich_geography(
            result,
            [GPSObservation.model_validate(record) for record in observations],
            provider,
            OSMWayTagLookup(way_index_path),
            settlements,
            osm_pbf_checksum=pbf_checksum,
            administrative_boundaries=boundaries,
            pbf_path=pbf_path,
            way_tag_cache_path=cache / f"way-tags-{pbf_checksum[:16]}.sqlite",
            settlement_error=settlement_error,
            administrative_boundary_error=boundary_error,
        )
        warnings = [
            {"code": "GEOGRAPHIC_PROVIDER_WARNING", "message": item.message}
            for item in geography.provider_errors
        ]
        options.update({
            "provider_id": geography.provider_id,
            "provider_version": geography.provider_version,
            "enrichment_version": geography.enrichment_version,
            "osm_pbf_checksum": pbf_checksum,
            "match_coverage": geography.match_coverage,
            "explicit_speed_limit_coverage": geography.explicit_speed_limit_coverage,
            "place_name_coverage": geography.place_name_coverage,
        })
        if required and warnings:
            raise RuntimeError("Required geographic enrichment returned provider errors.")
        return geography, warnings, options
    except (OSError, RuntimeError, ValueError) as error:
        if required:
            raise
        return None, [{
            "code": "GEOGRAPHIC_ENRICHMENT_DEGRADED",
            "message": str(error)[:1000],
        }], options


def run_analysis_job(
    test_id: str,
    run_id: str,
    job: dict[str, Any],
    configuration: dict[str, Any],
) -> dict[str, Any]:
    core = CoreClient()
    heartbeat = Heartbeat(core, job)
    stage = "WORKER_START"
    started_at = datetime.now(timezone.utc)
    registered = True
    try:
        core.start_job(job["id"], job["worker_id"], job["lease_token"])
        heartbeat.start()
        _progress(core, job, run_id, 2, "INPUT_LOADING")
        _check_cancelled(core, job)
        core_test = core.get_test(test_id)
        if core_test.get("status") != "READY":
            raise ValueError("The selected test environment is not READY.")
        schema = authorized_test_schema(test_id, core_test)
        source_revision = core_test.get("dataset_revision")
        directory = core.get_directory(test_id)
        if directory.get("dataset_revision") != source_revision:
            raise ValueError("Core returned inconsistent source and identity revisions.")
        identity_snapshot = snapshot_driver_directory(directory)
        observations = load_raw_observations(schema)
        _progress(
            core, job, run_id, 12, "INPUT_LOADING",
            raw_observation_count=len(observations),
            driver_count=len(identity_snapshot.drivers),
        )
        heartbeat.check()
        _check_cancelled(core, job)

        stage = "BASE_ANALYSIS"
        _progress(core, job, run_id, 15, stage)
        analysis_configuration = AnalysisConfig.model_validate(
            configuration["analysis_configuration"]
        )
        analysis = AnalysisEngine(analysis_configuration).analyze(
            observations,
            AnalysisContext(
                test_environment_id=test_id,
                dataset_revision=source_revision,
            ),
            include_intervals=True,
        )
        _progress(
            core, job, run_id, 48, stage,
            analyzed_driver_count=analysis.dataset_statistics.successfully_analyzed_driver_count,
            event_count=len(analysis.events),
        )
        heartbeat.check()
        _check_cancelled(core, job)

        stage = "GEOGRAPHIC_ENRICHMENT"
        _progress(core, job, run_id, 50, stage)
        geography, provider_warnings, enrichment_configuration = _geographic_results(
            analysis,
            observations,
            configuration.get("geographic_enrichment", {}),
        )
        _progress(
            core, job, run_id, 65, stage,
            enabled=enrichment_configuration["enabled"],
            matched_interval_count=getattr(geography, "matched_interval_count", 0),
        )
        heartbeat.check()
        _check_cancelled(core, job)

        stage = "TEMPORAL_AGGREGATION"
        _progress(core, job, run_id, 67, stage)
        temporal = build_temporal_summaries(
            analysis,
            timezone_name=analysis_configuration.timezone,
            long_stop_threshold_minutes=settings.long_stop_threshold_minutes,
        )
        _progress(
            core, job, run_id, 72, stage,
            trip_count=len(temporal.inferred_trips),
            daily_summary_count=len(temporal.daily_summaries),
        )

        stage = "SEMANTIC_CHUNKING"
        _progress(core, job, run_id, 74, stage)
        chunking = analysis_configuration.chunking
        chunking_strategy = resolve_chunking_strategy(
            chunking.strategy_id,
            chunking.strategy_version,
        )
        semantic = enrich_analysis_result(
            analysis,
            identity_snapshot,
            geography=geography,
            temporal=temporal,
            chunking_strategy=chunking_strategy,
        )
        _progress(
            core, job, run_id, 84, stage,
            document_count=len(semantic.documents),
            estimated_token_count=semantic.metadata.estimated_token_count,
        )
        heartbeat.check()
        _check_cancelled(core, job)

        stage = "RESULT_VALIDATION"
        _progress(core, job, run_id, 86, stage)
        if (
            semantic.metadata.driver_identity_snapshot_checksum != identity_snapshot.checksum
            or semantic.metadata.dataset_revision != source_revision
        ):
            raise ValueError("Semantic corpus failed source identity validation.")
        corpus_id = str(uuid5(
            NAMESPACE_URL,
            "gps-track-rag/corpus/"
            f"{test_id}/{source_revision}/{semantic.metadata.semantic_corpus_checksum}",
        ))
        events = [event.model_dump(mode="json") for event in analysis.events]
        trips = [_jsonable(item) for item in temporal.inferred_trips]
        summaries = [
            {"summary_type": "DAILY", "record": _jsonable(item)}
            for item in temporal.daily_summaries
        ] + [
            {"summary_type": "DRIVER_PERIOD", "record": _jsonable(item)}
            for item in temporal.driver_period_summaries
        ]
        documents = [document.model_dump(mode="json") for document in semantic.documents]
        finished_at = datetime.now(timezone.utc)
        statistics = {
            "dataset": analysis.dataset_statistics.model_dump(mode="json"),
            "trip_count": len(trips),
            "daily_summary_count": len(temporal.daily_summaries),
            "driver_period_summary_count": len(temporal.driver_period_summaries),
            "document_count": len(documents),
            "estimated_token_count": semantic.metadata.estimated_token_count,
            "geographic": {
                key: enrichment_configuration.get(key)
                for key in (
                    "enabled", "match_coverage", "explicit_speed_limit_coverage",
                    "place_name_coverage", "matched_interval_count",
                )
            },
        }
        run = {
            "analysis_run_id": run_id,
            "dataset_revision": source_revision,
            "input_observation_checksum": analysis.manifest.input_observations_checksum,
            "driver_identity_snapshot_checksum": identity_snapshot.checksum,
            "analyzer_version": ANALYZER_VERSION,
            "effective_analysis_configuration": analysis_configuration.model_dump(mode="json"),
            "analysis_configuration_hash": analysis.manifest.analysis_config_hash,
            "detector_versions": analysis.manifest.detector_versions,
            "geographic_provider_version": enrichment_configuration.get("provider_version"),
            "geographic_dataset_checksum": enrichment_configuration.get("osm_pbf_checksum"),
            "enrichment_configuration": enrichment_configuration,
            "enrichment_configuration_hash": _stable_hash(enrichment_configuration),
            "execution_started_at": started_at.isoformat(),
            "execution_finished_at": finished_at.isoformat(),
            "execution_duration_seconds": (finished_at - started_at).total_seconds(),
            "result_checksum": analysis.manifest.semantic_result_checksum,
            "result_statistics": statistics,
            "provider_warnings": provider_warnings,
        }
        stage = "PERSISTENCE"
        _progress(core, job, run_id, 92, stage)
        publication = {
            "analysis_run": run,
            "corpus": {
                "corpus_id": corpus_id,
                "manifest": semantic.corpus_manifest.model_dump(mode="json"),
                "geographic_provenance": enrichment_configuration,
            },
            "events": events,
            "trips": trips,
            "summaries": summaries,
            "documents": documents,
        }
        heartbeat.check()
        _check_cancelled(core, job)
        stage = "PUBLICATION"
        _progress(core, job, run_id, 97, stage)
        result = core.publish(test_id, job, run_id, publication)
        return result
    except AnalysisCancelled as error:
        logger.info("Analysis run %s cancellation requested", run_id)
        core.finish(
            test_id,
            job,
            run_id,
            "CANCELLED",
            {"code": "CANCELLED", "message": str(error), "stage": stage, "job_id": job["id"]},
        )
        return {"analysis_run_id": run_id, "status": "CANCELLED"}
    except (CoreRequestError, ValidationError, ValueError, RuntimeError, OSError) as error:
        logger.exception("Analysis run %s failed during %s", run_id, stage)
        details = {
            "code": "ANALYSIS_FAILED",
            "message": str(error)[:2000],
            "stage": stage,
            "exception_type": type(error).__name__,
            "job_id": job["id"],
        }
        if registered:
            core.finish(test_id, job, run_id, "FAILED", details)
        return {"analysis_run_id": run_id, "status": "FAILED", "error_details": details}
    except Exception as error:
        logger.exception("Unexpected Analyzer worker failure for run %s", run_id)
        details = {
            "code": "WORKER_FAILURE",
            "message": str(error)[:2000],
            "stage": stage,
            "exception_type": type(error).__name__,
            "job_id": job["id"],
        }
        if registered:
            core.finish(test_id, job, run_id, "FAILED", details)
        return {"analysis_run_id": run_id, "status": "FAILED", "error_details": details}
    finally:
        heartbeat.stop()
