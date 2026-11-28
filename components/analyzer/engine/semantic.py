from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from .models import AnalysisResult, AnalyzedEvent, SHA256Hex
from .geography import (
    OSM_BOUNDARY_SCHEMA_VERSION,
    GeographicEnrichmentResult,
    GeographicEvent,
    PlaceReference,
    RoadReference,
)
from .temporal import TemporalSummaryResult


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SemanticDocumentType(StrEnum):
    ATOMIC_EVENT = "ATOMIC_EVENT"
    MOVEMENT_SEGMENT = "MOVEMENT_SEGMENT"
    STOP_EVENT = "STOP_EVENT"
    OBSERVATION_GAP = "OBSERVATION_GAP"
    GPS_OUTLIER = "GPS_OUTLIER"
    MOVEMENT = "MOVEMENT"
    STOP = "STOP"
    GPS_OBSERVATION_GAP = "GPS_OBSERVATION_GAP"
    POSSIBLE_SPEEDING = "POSSIBLE_SPEEDING"
    CITY_VISIT = "CITY_VISIT"
    GEOGRAPHIC_PLACE = "GEOGRAPHIC_PLACE"
    CITY_PROXIMITY = "CITY_PROXIMITY"
    TRIP_SUMMARY = "TRIP_SUMMARY"
    INFERRED_TRIP_SUMMARY = "INFERRED_TRIP_SUMMARY"
    DAILY_SUMMARY = "DAILY_SUMMARY"
    DRIVER_PERIOD_SUMMARY = "DRIVER_PERIOD_SUMMARY"


class DriverIdentity(FrozenModel):
    driver_id: UUID
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    driver_code: Annotated[str, Field(pattern=r"^DR-[0-9]{3,}$")] | None = None


class DriverIdentitySnapshot(FrozenModel):
    test_environment_id: UUID
    dataset_revision: int = Field(ge=0)
    drivers: tuple[DriverIdentity, ...]
    checksum: SHA256Hex


class SemanticDocumentProvenance(FrozenModel):
    test_environment_id: UUID
    dataset_revision: int = Field(ge=0)
    raw_observation_checksum: SHA256Hex
    driver_identity_snapshot_checksum: SHA256Hex
    analysis_configuration_checksum: SHA256Hex
    source_semantic_result_checksum: SHA256Hex
    source_event_ids: tuple[UUID, ...]
    source_interval_ids: tuple[str, ...] = ()
    source_trip_ids: tuple[UUID, ...] = ()
    source_summary_ids: tuple[UUID, ...] = ()


class SemanticDocumentMetadata(FrozenModel):
    driver_id: UUID
    historical_start_at: str | None = None
    historical_end_at: str | None = None
    estimated_duration_seconds: float | None = Field(default=None, ge=0)
    estimated_distance_meters: float | None = Field(default=None, ge=0)
    estimated_speed_kmh: float | None = Field(default=None, ge=0)
    reference_speed_limit_kmh: float | None = Field(default=None, gt=0)
    speed_limit_provenance: str = "UNKNOWN"
    match_quality: str | None = None
    geographic_provider_id: str | None = None
    geographic_provider_version: str | None = None
    geographic_enrichment_version: str | None = None
    osm_pbf_checksum: SHA256Hex | None = None
    road_references: tuple[RoadReference, ...] = ()
    place: PlaceReference | None = None
    evidence_limitations: tuple[str, ...] = ()
    algorithm_versions: dict[str, str] = Field(default_factory=dict)
    chunking_strategy_id: str
    chunking_strategy_version: str
    hierarchy_level: Literal["EVENT", "TRIP", "DAY", "DRIVER_PERIOD"]
    parent_document_ids: tuple[UUID, ...] = ()
    estimated_token_count: int = Field(ge=0)
    metrics: dict[str, int | float | str | bool | None] = Field(default_factory=dict)


class SemanticDocument(FrozenModel):
    document_id: UUID
    document_type: SemanticDocumentType
    event_type: Literal[
        "MOVEMENT",
        "STOP",
        "OBSERVATION_GAP",
        "GPS_OUTLIER",
        "POSSIBLE_SPEEDING",
        "CITY_VISIT",
        "CITY_PROXIMITY",
    ] | None = None
    driver_id: UUID
    driver_first_name: str | None = None
    driver_last_name: str | None = None
    driver_display_name: str | None = None
    driver_code: Annotated[str, Field(pattern=r"^DR-[0-9]{3,}$")] | None = None
    identity_fallback_used: bool = False
    title: str
    content: str = Field(min_length=1)
    language: Literal["en"] = "en"
    provenance: SemanticDocumentProvenance
    metadata: SemanticDocumentMetadata


class ChunkingStrategy(Protocol):
    strategy_id: str
    strategy_version: str

    def arrange(
        self, documents: tuple[SemanticDocument, ...]
    ) -> tuple[SemanticDocument, ...]: ...


class HierarchicalBaselineChunkingStrategy:
    strategy_id = "hierarchical-baseline"
    strategy_version = "1.0.0"

    def arrange(
        self, documents: tuple[SemanticDocument, ...]
    ) -> tuple[SemanticDocument, ...]:
        parents: dict[UUID, list[UUID]] = {item.document_id: [] for item in documents}
        for child in documents:
            if child.metadata.hierarchy_level == "DRIVER_PERIOD":
                continue
            for candidate in documents:
                if candidate.document_id == child.document_id:
                    continue
                if candidate.driver_id != child.driver_id:
                    continue
                if _is_parent(candidate, child):
                    parents[child.document_id].append(candidate.document_id)
        arranged = tuple(
            item.model_copy(update={
                "metadata": item.metadata.model_copy(update={
                    "parent_document_ids": tuple(sorted(
                        parents[item.document_id], key=str
                    )),
                }),
            })
            for item in documents
        )
        return tuple(sorted(arranged, key=lambda item: (
            str(item.driver_id),
            item.metadata.hierarchy_level,
            item.metadata.historical_start_at or "",
            str(item.document_id),
        )))


class HierarchicalEnrichedChunkingStrategy:
    strategy_id = "hierarchical-enriched"
    strategy_version = "1.0.0"

    def arrange(
        self, documents: tuple[SemanticDocument, ...]
    ) -> tuple[SemanticDocument, ...]:
        baseline = HierarchicalBaselineChunkingStrategy()
        return baseline.arrange(documents)


CHUNKING_STRATEGIES: dict[str, type[ChunkingStrategy]] = {
    "hierarchical-baseline": HierarchicalBaselineChunkingStrategy,
    "hierarchical-enriched": HierarchicalEnrichedChunkingStrategy,
}


def resolve_chunking_strategy(
    strategy_id: str,
    strategy_version: str = "1.0.0",
) -> ChunkingStrategy:
    strategy_type = CHUNKING_STRATEGIES.get(strategy_id)
    if strategy_type is None:
        raise ValueError(f"Unknown chunking strategy: {strategy_id}")
    strategy = strategy_type()
    if strategy.strategy_version != strategy_version:
        raise ValueError(
            f"Unsupported chunking strategy version {strategy_version} "
            f"for {strategy_id}"
        )
    return strategy


class SemanticEnrichmentMetadata(FrozenModel):
    test_environment_id: UUID
    dataset_revision: int = Field(ge=0)
    raw_observation_checksum: SHA256Hex
    driver_identity_snapshot_checksum: SHA256Hex
    analysis_configuration_checksum: SHA256Hex
    source_semantic_result_checksum: SHA256Hex
    semantic_corpus_checksum: SHA256Hex
    driver_count: int = Field(ge=0)
    document_count: int = Field(ge=0)
    missing_identity_driver_ids: tuple[UUID, ...] = ()
    chunking_strategy_id: str = "hierarchical-baseline"
    chunking_strategy_version: str = "1.0.0"
    document_counts_by_type: dict[str, int] = Field(default_factory=dict)
    estimated_token_count: int = Field(ge=0, default=0)


class SemanticCorpusManifest(FrozenModel):
    test_environment_id: UUID
    dataset_revision: int = Field(ge=0)
    raw_observation_checksum: SHA256Hex
    driver_identity_snapshot_checksum: SHA256Hex
    analysis_configuration_checksum: SHA256Hex
    source_semantic_result_checksum: SHA256Hex
    semantic_corpus_checksum: SHA256Hex
    document_count: int = Field(ge=0)
    chunking_strategy_id: str = "hierarchical-baseline"
    chunking_strategy_version: str = "1.0.0"
    document_counts_by_type: dict[str, int] = Field(default_factory=dict)
    estimated_token_count: int = Field(ge=0, default=0)


class SemanticEnrichmentResult(FrozenModel):
    metadata: SemanticEnrichmentMetadata
    corpus_manifest: SemanticCorpusManifest
    documents: tuple[SemanticDocument, ...]


def snapshot_driver_directory(payload: Mapping[str, object]) -> DriverIdentitySnapshot:
    """Validate and hash one Core directory response as a consistent snapshot."""
    test_id = payload.get("test_id", payload.get("test_environment_id"))
    raw_drivers = payload.get("drivers")
    if not isinstance(raw_drivers, list):
        raise ValueError("Driver directory response must contain a drivers array.")
    drivers = tuple(sorted(
        (DriverIdentity.model_validate(driver) for driver in raw_drivers),
        key=lambda driver: str(driver.driver_id),
    ))
    ids = [driver.driver_id for driver in drivers]
    if len(ids) != len(set(ids)):
        raise ValueError("Driver directory contains duplicate driver IDs.")
    codes = [driver.driver_code for driver in drivers if driver.driver_code is not None]
    if len(codes) != len(set(codes)):
        raise ValueError("Driver directory contains duplicate driver codes.")
    canonical = json.dumps(
        [driver.model_dump(mode="json") for driver in drivers],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return DriverIdentitySnapshot(
        test_environment_id=test_id,
        dataset_revision=payload["dataset_revision"],
        drivers=drivers,
        checksum=hashlib.sha256(canonical).hexdigest(),
    )


def enrich_analysis_result(
    result: AnalysisResult,
    directory: DriverIdentitySnapshot | Mapping[str, object],
    *,
    geography: GeographicEnrichmentResult | None = None,
    temporal: TemporalSummaryResult | None = None,
    chunking_strategy: ChunkingStrategy | None = None,
) -> SemanticEnrichmentResult:
    snapshot = (
        directory
        if isinstance(directory, DriverIdentitySnapshot)
        else snapshot_driver_directory(directory)
    )
    manifest = result.manifest
    if (
        manifest.test_environment_id is not None
        and manifest.test_environment_id != snapshot.test_environment_id
    ):
        raise ValueError("Analysis and driver directory belong to different test environments.")
    if (
        manifest.dataset_revision is not None
        and manifest.dataset_revision != snapshot.dataset_revision
    ):
        raise ValueError("Analysis and driver directory revisions do not match.")

    identity_by_id = {driver.driver_id: driver for driver in snapshot.drivers}
    if chunking_strategy is None:
        strategy = HierarchicalBaselineChunkingStrategy()
    else:
        strategy = chunking_strategy
    extra_facts = [
        *(geography.events if geography is not None else ()),
        *(
            getattr(temporal, "inferred_trips", ())
            if temporal is not None else ()
        ),
        *(getattr(temporal, "daily_summaries", ()) if temporal is not None else ()),
        *(
            getattr(temporal, "driver_period_summaries", ())
            if temporal is not None else ()
        ),
    ]
    driver_ids = sorted({
        *(event.driver_id for event in result.events),
        *(fact.driver_id for fact in extra_facts),
    }, key=str)
    missing_ids = tuple(driver_id for driver_id in driver_ids if driver_id not in identity_by_id)
    revision = snapshot.dataset_revision
    base_documents = [
        _event_document(
            event,
            identity_by_id.get(event.driver_id),
            snapshot,
            revision,
            manifest.input_observations_checksum,
            manifest.analysis_config_hash,
            manifest.semantic_result_checksum,
            snapshot.test_environment_id,
            strategy,
            geography,
            result,
        )
        for event in result.events
    ]
    if geography is not None:
        base_documents.extend(
            _geographic_document(
                event,
                identity_by_id.get(event.driver_id),
                snapshot,
                revision,
                manifest.input_observations_checksum,
                manifest.analysis_config_hash,
                manifest.semantic_result_checksum,
                snapshot.test_environment_id,
                strategy,
            )
            for event in geography.events
        )
    if temporal is not None:
        for collection_name, document_type, hierarchy_level in (
            ("inferred_trips", SemanticDocumentType.TRIP_SUMMARY, "TRIP"),
            ("daily_summaries", SemanticDocumentType.DAILY_SUMMARY, "DAY"),
            (
                "driver_period_summaries",
                SemanticDocumentType.DRIVER_PERIOD_SUMMARY,
                "DRIVER_PERIOD",
            ),
        ):
            base_documents.extend(
                _summary_document(
                    item,
                    document_type,
                    hierarchy_level,
                    identity_by_id.get(item.driver_id),
                    snapshot,
                    revision,
                    manifest.input_observations_checksum,
                    manifest.analysis_config_hash,
                    manifest.semantic_result_checksum,
                    snapshot.test_environment_id,
                    strategy,
                    geography,
                )
                for item in getattr(temporal, collection_name, ())
            )
    documents = strategy.arrange(tuple(base_documents))
    corpus_payload = [
        document.model_dump(mode="json")
        for document in sorted(documents, key=lambda item: str(item.document_id))
    ]
    corpus_checksum = _stable_hash(corpus_payload)
    document_counts = dict(sorted(
        _count_document_types(documents).items()
    ))
    token_count = sum(
        document.metadata.estimated_token_count for document in documents
    )
    metadata = SemanticEnrichmentMetadata(
        test_environment_id=snapshot.test_environment_id,
        dataset_revision=revision,
        raw_observation_checksum=manifest.input_observations_checksum,
        driver_identity_snapshot_checksum=snapshot.checksum,
        analysis_configuration_checksum=manifest.analysis_config_hash,
        source_semantic_result_checksum=manifest.semantic_result_checksum,
        semantic_corpus_checksum=corpus_checksum,
        driver_count=len(snapshot.drivers),
        document_count=len(documents),
        missing_identity_driver_ids=missing_ids,
        chunking_strategy_id=strategy.strategy_id,
        chunking_strategy_version=strategy.strategy_version,
        document_counts_by_type=document_counts,
        estimated_token_count=token_count,
    )
    corpus_manifest = SemanticCorpusManifest(
        test_environment_id=snapshot.test_environment_id,
        dataset_revision=revision,
        raw_observation_checksum=manifest.input_observations_checksum,
        driver_identity_snapshot_checksum=snapshot.checksum,
        analysis_configuration_checksum=manifest.analysis_config_hash,
        source_semantic_result_checksum=manifest.semantic_result_checksum,
        semantic_corpus_checksum=corpus_checksum,
        document_count=len(documents),
        chunking_strategy_id=strategy.strategy_id,
        chunking_strategy_version=strategy.strategy_version,
        document_counts_by_type=document_counts,
        estimated_token_count=token_count,
    )
    return SemanticEnrichmentResult(
        metadata=metadata,
        corpus_manifest=corpus_manifest,
        documents=documents,
    )


def _enriched_event_content(
    event: AnalyzedEvent,
    label: str,
    time_range: str,
    duration_minutes: int,
    geography: GeographicEnrichmentResult | None,
) -> str:
    attrs = event.attributes.model_dump(mode="python")
    date = event.started_at.strftime("%Y-%m-%d")
    if event.event_type == "MOVEMENT":
        distance_km = (event.distance_meters or 0) / 1000
        parts = [
            f"Movement segment for driver {label}.",
            f"Observed from {event.started_at.isoformat()} through "
            f"{event.ended_at.isoformat()} on {date}.",
            f"Movement duration: {duration_minutes} minutes.",
            f"Estimated straight-line displacement: {distance_km:.2f} km.",
        ]
        average_speed = attrs.get("time_weighted_average_speed_kmh")
        maximum_speed = attrs.get("maximum_interval_estimated_speed_kmh")
        if isinstance(average_speed, (int, float)):
            parts.append(
                f"Estimated time-weighted movement speed: {average_speed:.1f} km/h "
                "(GPS displacement divided by elapsed interval time)."
            )
        if isinstance(maximum_speed, (int, float)):
            parts.append(
                f"Maximum reliable observed interval speed: {maximum_speed:.1f} km/h."
            )
        start_latitude = attrs.get("start_latitude")
        start_longitude = attrs.get("start_longitude")
        end_latitude = attrs.get("end_latitude")
        end_longitude = attrs.get("end_longitude")
        if all(isinstance(value, (int, float)) for value in (
            start_latitude, start_longitude, end_latitude, end_longitude
        )):
            parts.append(
                f"Start coordinates: {start_latitude:.5f}, {start_longitude:.5f}. "
                f"End coordinates: {end_latitude:.5f}, {end_longitude:.5f} "
                "(latitude, longitude)."
            )
        road_names: list[str] = []
        road_references: list[str] = []
        speed_limits: list[str] = []
        if geography is not None:
            for match in geography.matched_intervals:
                if match.driver_id != event.driver_id or not match.matched:
                    continue
                if (
                    match.started_at >= event.ended_at
                    or match.ended_at <= event.started_at
                ):
                    continue
                for road in match.roads:
                    if road.name:
                        road_names.append(road.name)
                    road_references.append(str(road.way_id))
                    if (
                        road.explicit_speed_limit_kmh is not None
                        and road.speed_limit_source == "OSM_EXPLICIT"
                    ):
                        speed_limits.append(
                            f"{road.explicit_speed_limit_kmh:.1f} km/h "
                            f"(OSM way {road.way_id})"
                        )
        if road_names:
            parts.append("Matched road names: " + ", ".join(sorted(set(road_names))) + ".")
        if road_references:
            parts.append(
                "Matched OSM way identifiers: "
                + ", ".join(sorted(set(road_references)))
                + "."
            )
        if speed_limits:
            parts.append("Observed explicit OSM speed limits: " + "; ".join(sorted(set(speed_limits))) + ".")
        if geography is not None:
            if geography.match_coverage < 1:
                parts.append(
                    f"Geographic match coverage for the run was {geography.match_coverage:.1%}; "
                    "not every interval is matched."
                )
        if event.distance_meters is not None:
            parts.append("Distance is GPS geodesic displacement, not road mileage.")
        return " ".join(parts)
    if event.event_type == "STOP":
        center_latitude = attrs.get("center_latitude")
        center_longitude = attrs.get("center_longitude")
        parts = [
            f"Observed GPS stop for driver {label}.",
            f"Time range: {time_range}.",
            f"Observed stop duration: {duration_minutes} minutes.",
        ]
        if isinstance(center_latitude, (int, float)) and isinstance(
            center_longitude, (int, float)
        ):
            parts.append(
                f"Representative stop coordinates: {center_latitude:.5f}, "
                f"{center_longitude:.5f} (latitude, longitude)."
            )
        place_matches: list[str] = []
        if geography is not None:
            for place_event in geography.events:
                if place_event.driver_id != event.driver_id:
                    continue
                if (
                    place_event.started_at >= event.ended_at
                    or place_event.ended_at <= event.started_at
                ):
                    continue
                if place_event.place is not None:
                    place = place_event.place
                    place_matches.append(
                        f"{place.name} ({place.place_type}, "
                        f"{place.distance_meters / 1000:.1f} km from "
                        f"{'administrative boundary' if place.evidence_type == 'OSM_ADMIN_BOUNDARY' else 'settlement node'})"
                    )
        if place_matches:
            parts.append("Nearby/relevant settlement evidence: " + "; ".join(place_matches) + ".")
        parts.append(
            "This is a stationary-like GPS trace, not confirmed rest or a known stop purpose."
        )
        return " ".join(parts)
    if event.event_type == "OBSERVATION_GAP":
        displacement = attrs.get("displacement_meters")
        parts = [
            f"GPS observation gap for driver {label}.",
            f"Time range: {time_range}.",
            f"Gap duration: {duration_minutes} minutes.",
        ]
        if event.start_latitude is not None and event.start_longitude is not None:
            parts.append(
                f"Last observed coordinates: {event.start_latitude:.5f}, "
                f"{event.start_longitude:.5f}."
            )
        if event.end_latitude is not None and event.end_longitude is not None:
            parts.append(
                f"Next observed coordinates: {event.end_latitude:.5f}, "
                f"{event.end_longitude:.5f}."
            )
        if isinstance(displacement, (int, float)):
            parts.append(f"Geodesic displacement across the gap: {displacement:.1f} m.")
        parts.append("The missing-observation cause is unknown; movement during the gap is not inferred.")
        return " ".join(parts)
    suspicious_speed = attrs.get("suspicious_speed_kmh")
    jump_meters = attrs.get("minimum_jump_meters")
    return_distance = attrs.get("return_distance_meters")
    parts = [
        f"Possible GPS coordinate anomaly for driver {label}.",
        f"Time range: {time_range}.",
        f"Anomaly coordinate: {event.start_latitude:.5f}, "
        f"{event.start_longitude:.5f} (latitude, longitude).",
    ]
    if isinstance(suspicious_speed, (int, float)):
        parts.append(f"Suspicious adjacent interval speed: {suspicious_speed:.1f} km/h.")
    if isinstance(jump_meters, (int, float)):
        parts.append(f"Minimum jump measurement: {jump_meters:.1f} m.")
    if isinstance(return_distance, (int, float)):
        parts.append(f"Measured return distance: {return_distance:.1f} m.")
    parts.append(
        "This is a detector classification, not confirmed vehicle movement or real-world travel."
    )
    return " ".join(parts)


def _event_document(
    event: AnalyzedEvent,
    identity: DriverIdentity | None,
    snapshot: DriverIdentitySnapshot,
    revision: int,
    raw_checksum: str,
    config_checksum: str,
    source_result_checksum: str,
    test_environment_id: UUID,
    strategy: ChunkingStrategy | None = None,
    geography: GeographicEnrichmentResult | None = None,
    result: AnalysisResult | None = None,
) -> SemanticDocument:
    strategy = strategy or HierarchicalBaselineChunkingStrategy()
    first_name = identity.first_name if identity else None
    last_name = identity.last_name if identity else None
    display_name = identity.display_name if identity else None
    driver_code = identity.driver_code if identity else None
    if not display_name and first_name and last_name:
        display_name = f"{first_name} {last_name}"
    fallback = not bool(display_name or driver_code)
    label_parts = []
    if driver_code:
        label_parts.append(driver_code)
    if display_name:
        label_parts.append(display_name)
    label = " — ".join(label_parts) if label_parts else f"Driver ID {event.driver_id}"
    document_type = {
        "MOVEMENT": SemanticDocumentType.MOVEMENT_SEGMENT,
        "STOP": SemanticDocumentType.STOP_EVENT,
        "OBSERVATION_GAP": SemanticDocumentType.OBSERVATION_GAP,
        "GPS_OUTLIER": SemanticDocumentType.GPS_OUTLIER,
    }[event.event_type]
    date = event.started_at.strftime("%Y-%m-%d")
    duration_minutes = max(1, round(event.duration_seconds / 60))
    time_range = (
        f"from {event.started_at.isoformat()} through {event.ended_at.isoformat()}"
    )
    if strategy.strategy_id == "hierarchical-enriched":
        content = _enriched_event_content(
            event,
            label,
            time_range,
            duration_minutes,
            geography,
        )
    elif event.event_type == "OBSERVATION_GAP":
        content = (
            f"Driver {label} had a {duration_minutes}-minute GPS observation gap "
            f"on {date} ({time_range})."
        )
    elif event.event_type == "STOP":
        content = (
            f"Driver {label} had an observed GPS stop lasting {duration_minutes} "
            f"minutes on {date} ({time_range})."
        )
    elif event.event_type == "MOVEMENT":
        distance_km = (event.distance_meters or 0) / 1000
        content = (
            f"Driver {label} travelled an estimated {distance_km:.1f} km "
            f"over {duration_minutes} minutes on {date} ({time_range})."
        )
    else:
        content = (
            f"Driver {label} had a possible GPS coordinate anomaly on {date} "
            f"({time_range})."
        )
    provenance = SemanticDocumentProvenance(
        test_environment_id=test_environment_id,
        dataset_revision=revision,
        raw_observation_checksum=raw_checksum,
        driver_identity_snapshot_checksum=snapshot.checksum,
        analysis_configuration_checksum=config_checksum,
        source_semantic_result_checksum=source_result_checksum,
        source_event_ids=(event.event_id,),
    )
    metadata = SemanticDocumentMetadata(
        driver_id=event.driver_id,
        historical_start_at=event.started_at.isoformat(),
        historical_end_at=event.ended_at.isoformat(),
        estimated_duration_seconds=event.duration_seconds,
        estimated_distance_meters=event.distance_meters,
        estimated_speed_kmh=_event_speed(event),
        evidence_limitations=tuple(
            limitation
            for evidence in event.evidence
            for limitation in evidence.limitations
        ),
        algorithm_versions={event.algorithm_id: event.algorithm_version},
        chunking_strategy_id=strategy.strategy_id,
        chunking_strategy_version=strategy.strategy_version,
        hierarchy_level="EVENT",
        estimated_token_count=_estimate_tokens(content),
        metrics={
            "evidence_quality": event.evidence_quality.value,
            "evidence_count": len(event.evidence),
        },
    )
    event_document_seed = (
        f"gps-track-rag.semantic-document.v1/{event.event_id}/{document_type}/{snapshot.checksum}"
        if strategy.strategy_id == "hierarchical-baseline"
        else (
            f"gps-track-rag.semantic-document.v1/{event.event_id}/{document_type}/"
            f"{snapshot.checksum}/{strategy.strategy_id}/{strategy.strategy_version}"
        )
    )
    return SemanticDocument(
        document_id=uuid5(
            NAMESPACE_URL,
            event_document_seed,
        ),
        document_type=document_type,
        event_type=event.event_type,
        driver_id=event.driver_id,
        driver_first_name=first_name,
        driver_last_name=last_name,
        driver_display_name=display_name,
        driver_code=driver_code,
        identity_fallback_used=fallback,
        title=document_type.value.replace("_", " ").title(),
        content=content,
        language="en",
        provenance=provenance,
        metadata=metadata,
    )


def _geographic_document(
    event: GeographicEvent,
    identity: DriverIdentity | None,
    snapshot: DriverIdentitySnapshot,
    revision: int,
    raw_checksum: str,
    config_checksum: str,
    source_result_checksum: str,
    test_environment_id: UUID,
    strategy: ChunkingStrategy,
) -> SemanticDocument:
    identity_fields = _identity_fields(identity, event.driver_id)
    label = identity_fields["label"]
    time_range = (
        f"from {event.started_at.isoformat()} through {event.ended_at.isoformat()}"
    )
    if event.event_type == "POSSIBLE_SPEEDING":
        limit = event.reference_speed_limit_kmh
        if strategy.strategy_id == "hierarchical-enriched":
            duration_seconds = (event.ended_at - event.started_at).total_seconds()
            parts = [
                f"Possible speeding event for driver {label}.",
                f"Event time range: {time_range}.",
            ]
            if event.estimated_speed_kmh is not None:
                parts.append(
                    f"GPS-derived displacement speed: {event.estimated_speed_kmh:.1f} km/h."
                )
            if limit is not None:
                parts.append(
                    f"Applicable explicit OSM speed limit: {limit:.1f} km/h "
                    f"(source: {event.speed_limit_provenance})."
                )
                if event.estimated_speed_kmh is not None:
                    parts.append(
                        f"Difference above the limit: "
                        f"{event.estimated_speed_kmh - limit:.1f} km/h."
                    )
            parts.append(f"Event duration: {duration_seconds / 60:.1f} minutes.")
            if event.road_references:
                road_names = sorted({
                    road.name for road in event.road_references if road.name
                })
                road_ids = sorted({str(road.way_id) for road in event.road_references})
                if road_names:
                    parts.append("Matched road names: " + ", ".join(road_names) + ".")
                if road_ids:
                    parts.append("Matched OSM way identifiers: " + ", ".join(road_ids) + ".")
            if event.match_quality:
                parts.append(f"Geographic match quality: {event.match_quality}.")
            if event.source_interval_ids:
                parts.append(
                    "Evidence scope: " + str(len(event.source_interval_ids))
                    + " reliable source interval reference(s)."
                )
            if event.evidence_limitations:
                parts.append("Evidence limitations: " + " ".join(event.evidence_limitations))
            parts.append("This is a possible-speeding signal, not a verified legal violation.")
            content = " ".join(parts)
        else:
            content = (
                f"Driver {label} had an estimated GPS displacement speed of "
                f"{event.estimated_speed_kmh:.1f} km/h on an OSM road with an "
                f"explicit reference speed limit of {limit:.1f} km/h {time_range}. This is a "
                "possible-speeding signal, not a verified legal violation."
            )
    elif event.event_type == "CITY_VISIT":
        place = event.place
        if strategy.strategy_id == "hierarchical-enriched":
            content = (
                f"City visit evidence for driver {label}. "
                f"Observed GPS time range: {time_range}. "
                f"Settlement: {place.name} ({place.place_type}). "
                f"The coordinates lie inside the OSM administrative boundary "
                f"(relation {place.osm_relation_id}). "
                f"Match quality: {event.match_quality or 'UNKNOWN'}. "
                "This boundary classification is inferred from estimated GPS "
                "coordinates and does not confirm rest, a visit purpose, or legal presence."
            )
        else:
            content = (
                f"Driver {label} had an observed GPS stop inside the OSM "
                f"administrative boundary for {place.name} ({place.place_type}) "
                f"{time_range}. This boundary classification is based on "
                "estimated GPS coordinates."
            )
    else:
        place = event.place
        if strategy.strategy_id == "hierarchical-enriched":
            content = (
                f"City proximity evidence for driver {label}. "
                f"Observed GPS stop time range: {time_range}. "
                f"Settlement: {place.name} ({place.place_type}). "
                f"Distance to settlement node: {place.distance_meters / 1000:.1f} km "
                f"(coordinates {place.latitude:.5f}, {place.longitude:.5f}). "
                f"Match quality: {event.match_quality or 'UNKNOWN'}. "
                "This indicates proximity, not entry into an administrative boundary."
            )
        else:
            content = (
                f"Driver {label} had an observed GPS stop near the OSM settlement "
                f"{place.name} ({place.place_type}), approximately "
                f"{place.distance_meters / 1000:.1f} km from the settlement node. "
                f"The observed stop occurred {time_range}. "
                "This indicates proximity, not entry into an administrative boundary."
            )
    source_material = (
        str(event.event_id)
        if event.event_id
        else f"{event.driver_id}/{event.started_at.isoformat()}"
    )
    document_type = SemanticDocumentType(event.event_type)
    provenance = SemanticDocumentProvenance(
        test_environment_id=test_environment_id,
        dataset_revision=revision,
        raw_observation_checksum=raw_checksum,
        driver_identity_snapshot_checksum=snapshot.checksum,
        analysis_configuration_checksum=config_checksum,
        source_semantic_result_checksum=source_result_checksum,
        source_event_ids=event.source_event_ids,
        source_interval_ids=event.source_interval_ids,
    )
    metadata = SemanticDocumentMetadata(
        driver_id=event.driver_id,
        historical_start_at=event.started_at.isoformat(),
        historical_end_at=event.ended_at.isoformat(),
        estimated_duration_seconds=(event.ended_at - event.started_at).total_seconds(),
        estimated_speed_kmh=event.estimated_speed_kmh,
        reference_speed_limit_kmh=event.reference_speed_limit_kmh,
        speed_limit_provenance=event.speed_limit_provenance,
        match_quality=event.match_quality,
        geographic_provider_id=event.geographic_provider_id,
        geographic_provider_version=event.geographic_provider_version,
        geographic_enrichment_version=event.geographic_enrichment_version,
        osm_pbf_checksum=event.osm_pbf_checksum,
        road_references=event.road_references,
        place=event.place,
        evidence_limitations=event.evidence_limitations,
        algorithm_versions={
            "geographic_provider": (
                f"{event.geographic_provider_id}:"
                f"{event.geographic_provider_version}"
            ),
            "geographic_enrichment": (
                f"geographic-enrichment:{event.geographic_enrichment_version}"
            ),
            "osm_administrative_boundaries": (
                f"osm-boundaries:{OSM_BOUNDARY_SCHEMA_VERSION}"
            ),
        },
        chunking_strategy_id=strategy.strategy_id,
        chunking_strategy_version=strategy.strategy_version,
        hierarchy_level="EVENT",
        estimated_token_count=_estimate_tokens(content),
        metrics={
            "source_interval_count": len(event.source_interval_ids),
            "road_reference_count": len(event.road_references),
            "place_distance_meters": (
                event.place.distance_meters if event.place is not None else None
            ),
        },
    )
    geographic_document_seed = (
        f"gps-track-rag.semantic-document.v2/{source_material}/{document_type.value}/{snapshot.checksum}"
        if strategy.strategy_id == "hierarchical-baseline"
        else (
            f"gps-track-rag.semantic-document.v2/{source_material}/{document_type.value}/"
            f"{snapshot.checksum}/{strategy.strategy_id}/{strategy.strategy_version}"
        )
    )
    return SemanticDocument(
        document_id=uuid5(
            NAMESPACE_URL,
            geographic_document_seed,
        ),
        document_type=document_type,
        event_type=event.event_type,
        driver_id=event.driver_id,
        driver_first_name=identity_fields["first_name"],
        driver_last_name=identity_fields["last_name"],
        driver_display_name=identity_fields["display_name"],
        driver_code=identity_fields["driver_code"],
        identity_fallback_used=identity_fields["fallback"],
        title=document_type.value.replace("_", " ").title(),
        content=content,
        language="en",
        provenance=provenance,
        metadata=metadata,
    )


def _summary_document(
    summary: object,
    document_type: SemanticDocumentType,
    hierarchy_level: Literal["TRIP", "DAY", "DRIVER_PERIOD"],
    identity: DriverIdentity | None,
    snapshot: DriverIdentitySnapshot,
    revision: int,
    raw_checksum: str,
    config_checksum: str,
    source_result_checksum: str,
    test_environment_id: UUID,
    strategy: ChunkingStrategy,
    geography: GeographicEnrichmentResult | None = None,
) -> SemanticDocument:
    data = _model_mapping(summary)
    driver_id = UUID(str(data["driver_id"]))
    identity_fields = _identity_fields(identity, driver_id)
    start = _first_value(data, "started_at", "period_start_at", "historical_start_at")
    end = _first_value(data, "ended_at", "period_end_at", "historical_end_at")
    start_text = _time_string(start)
    end_text = _time_string(end)
    duration = _numeric_value(data, "duration_seconds", "observation_horizon_seconds")
    if duration == 0:
        duration = sum(
            _numeric_value(data, key)
            for key in (
                "movement_duration_seconds",
                "observed_stop_duration_seconds",
                "observation_gap_duration_seconds",
                "unknown_duration_seconds",
            )
        )
    distance = _numeric_value(
        data,
        "estimated_distance_meters",
        "movement_distance_meters",
        "estimated_observed_movement_distance_meters",
    )
    metrics = {
        key: value
        for key, value in data.items()
        if isinstance(value, (str, int, float, bool)) or value is None
    }
    if strategy.strategy_id == "hierarchical-enriched":
        movement_duration = _numeric_value(data, "movement_duration_seconds")
        stop_duration = _numeric_value(data, "observed_stop_duration_seconds")
        gap_duration = _numeric_value(data, "observation_gap_duration_seconds")
        unknown_duration = _numeric_value(data, "unknown_duration_seconds")
        possible_speeding_count = 0
        if geography is not None:
            try:
                period_start = datetime.fromisoformat(start_text).astimezone(timezone.utc)
                period_end = datetime.fromisoformat(end_text).astimezone(timezone.utc)
            except ValueError:
                period_start = period_end = None
            if period_start is not None and period_end is not None:
                possible_speeding_count = sum(
                    1
                    for item in geography.events
                    if item.driver_id == driver_id
                    and item.event_type == "POSSIBLE_SPEEDING"
                    and item.started_at < period_end
                    and item.ended_at > period_start
                )
        if document_type == SemanticDocumentType.TRIP_SUMMARY:
            title = f"Inferred trip for driver {identity_fields['label']}"
            period_text = f"from {start_text} to {end_text}"
        elif document_type == SemanticDocumentType.DAILY_SUMMARY:
            local_date = str(_first_value(data, "local_date", "date") or start_text[:10])
            title = f"Daily GPS summary for driver {identity_fields['label']} on {local_date}"
            period_text = f"effective period {start_text} through {end_text}"
        else:
            title = f"Driver-period summary for {identity_fields['label']}"
            period_text = f"from {start_text} to {end_text}"
        content_parts = [
            f"{title}, {period_text}.",
            f"Estimated movement distance: {(distance or 0) / 1000:.2f} km.",
            f"Observed movement duration: {movement_duration / 3600:.2f} hours.",
            f"Observed stop duration: {stop_duration / 3600:.2f} hours.",
            f"Observation-gap duration: {gap_duration / 3600:.2f} hours.",
        ]
        if unknown_duration:
            content_parts.append(
                f"Unknown or unreliable duration: {unknown_duration / 3600:.2f} hours."
            )
        for key, label in (
            ("stop_count", "detected stops"),
            ("observation_gap_count", "observation gaps"),
            ("movement_segment_count", "movement segments"),
        ):
            value = data.get(key)
            if isinstance(value, (int, float)):
                content_parts.append(f"Detected {label}: {int(value)}.")
        if possible_speeding_count:
            content_parts.append(
                f"Possible-speeding evidence in this period: {possible_speeding_count} "
                "documented event(s)."
            )
        content_parts.append(
            "Aggregates reconcile observed GPS intervals; overlapping movement "
            "events are not added again."
        )
        content_parts.append(
            "Observed stops are not verified rest, and absence of speeding "
            "evidence is not proof of compliance."
        )
        content = " ".join(content_parts)
    elif document_type == SemanticDocumentType.TRIP_SUMMARY:
        content = (
            f"Inferred trip for driver {identity_fields['label']} from {start_text} "
            f"to {end_text}: {duration / 60:.0f} minutes and an estimated "
            f"{(distance or 0) / 1000:.1f} km of observed movement. "
            "Trip boundaries are inferred from GPS evidence."
        )
    elif document_type == SemanticDocumentType.DAILY_SUMMARY:
        local_date = str(_first_value(data, "local_date", "date") or start_text[:10])
        content = (
            f"Daily GPS summary for driver {identity_fields['label']} on {local_date}: "
            f"{duration / 3600:.2f} observed hours and an estimated "
            f"{(distance or 0) / 1000:.1f} km of movement, with unknown time "
            "kept separate from movement, stops, and gaps."
        )
    else:
        content = (
            f"Driver-period summary for {identity_fields['label']} from "
            f"{start_text} to {end_text}: {duration / 3600:.2f} observed hours "
            f"and an estimated {(distance or 0) / 1000:.1f} km of movement. "
            "Observed stops are not verified rest."
        )
    event_ids = tuple(
        UUID(str(value))
        for value in data.get("source_event_ids", data.get("event_ids", ()))
    )
    source_trip_values = data.get("inferred_trip_ids", ())
    if data.get("trip_id") is not None:
        source_trip_values = (*source_trip_values, data["trip_id"])
    source_trip_ids = tuple(UUID(str(value)) for value in source_trip_values)
    source_summary_ids = (
        (UUID(str(data["summary_id"])),)
        if data.get("summary_id") is not None and hierarchy_level in ("DAY", "DRIVER_PERIOD")
        else ()
    )
    interval_ids = tuple(
        str(value) for value in data.get("source_interval_ids", ())
    )
    if not interval_ids:
        interval_ids = tuple(
            f"{reference['driver_id']}/{reference['started_at']}/{reference['ended_at']}"
            for reference in data.get("source_references", ())
            if isinstance(reference, dict)
        )
    stable_source = str(
        data.get("summary_id")
        or data.get("trip_id")
        or data.get("summary_id")
        or _stable_hash(data)
    )
    provenance = SemanticDocumentProvenance(
        test_environment_id=test_environment_id,
        dataset_revision=revision,
        raw_observation_checksum=raw_checksum,
        driver_identity_snapshot_checksum=snapshot.checksum,
        analysis_configuration_checksum=config_checksum,
        source_semantic_result_checksum=source_result_checksum,
        source_event_ids=event_ids,
        source_interval_ids=interval_ids,
        source_trip_ids=source_trip_ids,
        source_summary_ids=source_summary_ids,
    )
    metadata = SemanticDocumentMetadata(
        driver_id=driver_id,
        historical_start_at=start_text,
        historical_end_at=end_text,
        estimated_duration_seconds=duration,
        estimated_distance_meters=distance,
        evidence_limitations=(
            "Summary is derived from observed GPS intervals and detector classifications.",
            "Observed stop time is not verified driver rest.",
            "Unknown and unreliable time remains separately accounted.",
        ),
        algorithm_versions={
            "temporal_aggregation": "temporal-summary:1.0.0",
        },
        chunking_strategy_id=strategy.strategy_id,
        chunking_strategy_version=strategy.strategy_version,
        hierarchy_level=hierarchy_level,
        estimated_token_count=_estimate_tokens(content),
        metrics=metrics,
    )
    summary_document_seed = (
        f"gps-track-rag.semantic-document.v2/{stable_source}/{document_type.value}/{snapshot.checksum}"
        if strategy.strategy_id == "hierarchical-baseline"
        else (
            f"gps-track-rag.semantic-document.v2/{stable_source}/{document_type.value}/"
            f"{snapshot.checksum}/{strategy.strategy_id}/{strategy.strategy_version}"
        )
    )
    return SemanticDocument(
        document_id=uuid5(
            NAMESPACE_URL,
            summary_document_seed,
        ),
        document_type=document_type,
        driver_id=driver_id,
        driver_first_name=identity_fields["first_name"],
        driver_last_name=identity_fields["last_name"],
        driver_display_name=identity_fields["display_name"],
        driver_code=identity_fields["driver_code"],
        identity_fallback_used=identity_fields["fallback"],
        title=document_type.value.replace("_", " ").title(),
        content=content,
        language="en",
        provenance=provenance,
        metadata=metadata,
    )


def _identity_fields(identity: DriverIdentity | None, driver_id: UUID) -> dict[str, object]:
    first_name = identity.first_name if identity else None
    last_name = identity.last_name if identity else None
    display_name = identity.display_name if identity else None
    if not display_name and first_name and last_name:
        display_name = f"{first_name} {last_name}"
    code = identity.driver_code if identity else None
    label = " — ".join(value for value in (code, display_name) if value)
    if not label:
        label = f"Driver ID {driver_id}"
    return {
        "first_name": first_name,
        "last_name": last_name,
        "display_name": display_name,
        "driver_code": code,
        "fallback": not bool(display_name or code),
        "label": label,
    }


def _model_mapping(value: object) -> dict[str, object]:
    if hasattr(value, "model_dump"):
        data = value.model_dump(mode="python")
    elif is_dataclass(value):
        data = asdict(value)
    elif isinstance(value, Mapping):
        data = dict(value)
    else:
        raise TypeError(f"Unsupported semantic summary type: {type(value).__name__}")
    return _json_compatible(data)


def _json_compatible(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_compatible(item) for item in value]
    return value


def _event_speed(event: AnalyzedEvent) -> float | None:
    attributes = event.attributes.model_dump(mode="python")
    return next((
        float(value)
        for key, value in attributes.items()
        if key in {
            "time_weighted_average_speed_kmh",
            "suspicious_speed_kmh",
        } and isinstance(value, (int, float))
    ), None)


def _first_value(data: Mapping[str, object], *keys: str) -> object | None:
    for key in keys:
        if data.get(key) is not None:
            return data[key]
    return None


def _numeric_value(data: Mapping[str, object], *keys: str) -> float:
    value = _first_value(data, *keys)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _time_string(value: object) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value or "unknown time")


def _estimate_tokens(content: str) -> int:
    return max(1, (len(content.encode("utf-8")) + 3) // 4)


def _count_document_types(
    documents: tuple[SemanticDocument, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for document in documents:
        document_type = document.document_type.value
        counts[document_type] = counts.get(document_type, 0) + 1
    return counts


def _is_parent(parent: SemanticDocument, child: SemanticDocument) -> bool:
    levels = {"EVENT": 0, "TRIP": 1, "DAY": 2, "DRIVER_PERIOD": 3}
    if (
        levels[parent.metadata.hierarchy_level]
        != levels[child.metadata.hierarchy_level] + 1
    ):
        return False
    parent_start = parent.metadata.historical_start_at
    parent_end = parent.metadata.historical_end_at
    child_start = child.metadata.historical_start_at
    child_end = child.metadata.historical_end_at
    if not all((parent_start, parent_end, child_start, child_end)):
        return False
    try:
        parent_start_at = datetime.fromisoformat(parent_start).astimezone(timezone.utc)
        parent_end_at = datetime.fromisoformat(parent_end).astimezone(timezone.utc)
        child_start_at = datetime.fromisoformat(child_start).astimezone(timezone.utc)
        child_end_at = datetime.fromisoformat(child_end).astimezone(timezone.utc)
    except ValueError:
        return False
    return parent_start_at <= child_end_at and parent_end_at >= child_start_at


def _stable_hash(payload: object) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
