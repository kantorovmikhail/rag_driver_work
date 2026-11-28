import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from engine import AnalysisConfig, AnalysisContext, AnalysisEngine, GPSObservation
from engine.export import export_analysis_result
from engine.geography import (
    GeographicIntervalMatch,
    GeographicEnrichmentResult,
    GeographicEvent,
    PlaceReference,
    RoadReference,
)
from engine.semantic import (
    HierarchicalBaselineChunkingStrategy,
    HierarchicalEnrichedChunkingStrategy,
    SemanticDocumentType,
    enrich_analysis_result,
    snapshot_driver_directory,
)


def _analysis(driver_id):
    start = datetime(2026, 1, 5, tzinfo=timezone.utc)
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=51.0,
            longitude=71.0 + offset,
        )
        for second, offset in ((0, 0), (60, 0.002))
    ]
    return AnalysisEngine(AnalysisConfig()).analyze(
        observations,
        AnalysisContext(
            test_environment_id="e2077e75-6a2d-44d9-b469-e4a24f956fad",
            dataset_revision=3,
        ),
    )


def _directory(driver_id, display_name="Данияр Ахметов"):
    return {
        "test_id": "e2077e75-6a2d-44d9-b469-e4a24f956fad",
        "dataset_revision": 3,
        "drivers": [{
            "driver_id": str(driver_id),
            "first_name": "Данияр",
            "last_name": "Ахметов",
            "display_name": display_name,
            "driver_code": "DR-001",
        }],
    }


def test_identity_snapshot_is_order_independent_and_name_sensitive():
    first_id, second_id = uuid4(), uuid4()
    payload = _directory(first_id)
    payload["drivers"].append({
        "driver_id": str(second_id),
        "first_name": "Алия",
        "last_name": "Жумабаева",
        "display_name": "Алия Жумабаева",
        "driver_code": "DR-002",
    })
    original = snapshot_driver_directory(payload)
    reversed_snapshot = snapshot_driver_directory({
        **payload,
        "drivers": list(reversed(payload["drivers"])),
    })
    renamed = snapshot_driver_directory({
        **payload,
        "drivers": [{**payload["drivers"][0], "display_name": "Данияр Садыков"},
                    payload["drivers"][1]],
    })

    assert original.checksum == reversed_snapshot.checksum
    assert original.checksum != renamed.checksum


def test_semantic_documents_include_identity_and_separate_checksums():
    driver_id = uuid4()
    analysis = _analysis(driver_id)
    before = enrich_analysis_result(analysis, _directory(driver_id))
    renamed = enrich_analysis_result(
        analysis,
        _directory(driver_id, display_name="Данияр Садыков"),
    )

    assert analysis.manifest.semantic_result_checksum == (
        renamed.metadata.source_semantic_result_checksum
    )
    assert before.metadata.driver_identity_snapshot_checksum != (
        renamed.metadata.driver_identity_snapshot_checksum
    )
    assert before.metadata.semantic_corpus_checksum != (
        renamed.metadata.semantic_corpus_checksum
    )
    assert before.documents
    document = before.documents[0]
    assert document.driver_id == driver_id
    assert document.driver_first_name == "Данияр"
    assert document.driver_last_name == "Ахметов"
    assert document.driver_code == "DR-001"
    assert "DR-001 — Данияр Ахметов" in document.content
    assert document.provenance.source_event_ids == (analysis.events[0].event_id,)


def test_enriched_strategy_is_distinct_and_preserves_baseline_content():
    driver_id = uuid4()
    analysis = _analysis(driver_id)
    baseline = enrich_analysis_result(
        analysis,
        _directory(driver_id),
        chunking_strategy=HierarchicalBaselineChunkingStrategy(),
    )
    enriched = enrich_analysis_result(
        analysis,
        _directory(driver_id),
        chunking_strategy=HierarchicalEnrichedChunkingStrategy(),
    )

    baseline_document = baseline.documents[0]
    enriched_document = next(
        item for item in enriched.documents
        if item.document_type == SemanticDocumentType.MOVEMENT_SEGMENT
    )
    assert baseline.metadata.chunking_strategy_id == "hierarchical-baseline"
    assert enriched.metadata.chunking_strategy_id == "hierarchical-enriched"
    assert baseline.metadata.semantic_corpus_checksum != enriched.metadata.semantic_corpus_checksum
    assert baseline_document.document_id != enriched_document.document_id
    assert "Estimated straight-line displacement" in enriched_document.content
    assert "Estimated time-weighted movement speed" in enriched_document.content
    assert "Start coordinates" in enriched_document.content
    assert enriched_document.metadata.chunking_strategy_version == "1.0.0"


def test_enriched_movement_uses_actual_matched_roads_and_explicit_limits():
    driver_id = uuid4()
    analysis = _analysis(driver_id)
    event = analysis.events[0]
    checksum = "b" * 64
    geography = GeographicEnrichmentResult(
        provider_id="test-provider",
        provider_version="2.0",
        enrichment_version="3.0",
        osm_pbf_checksum=checksum,
        matched_intervals=(
            GeographicIntervalMatch(
                interval_id="test/interval/1",
                driver_id=driver_id,
                started_at=event.started_at,
                ended_at=event.ended_at,
                matched=True,
                match_quality="HIGH",
                confidence_score=0.9,
                roads=(
                    RoadReference(
                        way_id=123,
                        name="Abay Avenue",
                        road_class="primary",
                        osm_highway="primary",
                        explicit_speed_limit_kmh=60,
                        speed_limit_source="OSM_EXPLICIT",
                    ),
                ),
                explicit_speed_limit_kmh=60,
                speed_limit_provenance="OSM_EXPLICIT",
            ),
        ),
        events=(),
        provider_errors=(),
        eligible_interval_count=1,
        matched_interval_count=1,
        explicit_speed_limit_interval_count=1,
        place_reference_observation_count=0,
        place_observation_count=0,
        match_coverage=1,
        explicit_speed_limit_coverage=1,
        place_name_coverage=0,
        trace_request_count=1,
        trace_cache_hit_count=0,
    )

    result = enrich_analysis_result(
        analysis,
        _directory(driver_id),
        geography=geography,
        chunking_strategy=HierarchicalEnrichedChunkingStrategy(),
    )
    document = next(
        item for item in result.documents
        if item.document_type == SemanticDocumentType.MOVEMENT_SEGMENT
    )
    assert "Abay Avenue" in document.content
    assert "123" in document.content
    assert "60.0 km/h" in document.content
    assert "Geographic match coverage" not in document.content


def test_missing_identity_uses_explicit_driver_id_fallback():
    driver_id = uuid4()
    result = enrich_analysis_result(
        _analysis(driver_id),
        {
            "test_id": "e2077e75-6a2d-44d9-b469-e4a24f956fad",
            "dataset_revision": 3,
            "drivers": [],
        },
    )

    assert result.documents[0].identity_fallback_used is True
    assert f"Driver ID {driver_id}" in result.documents[0].content
    assert result.metadata.missing_identity_driver_ids == (driver_id,)


def test_geographic_documents_preserve_actual_quality_and_provenance():
    driver_id = uuid4()
    analysis = _analysis(driver_id)
    event_time = analysis.events[0].started_at
    checksum = "a" * 64
    geographic_event = GeographicEvent(
        event_id=uuid4(),
        event_type="POSSIBLE_SPEEDING",
        driver_id=driver_id,
        geographic_provider_id="test-provider",
        geographic_provider_version="2.0",
        geographic_enrichment_version="3.0",
        osm_pbf_checksum=checksum,
        started_at=event_time,
        ended_at=event_time + timedelta(minutes=1),
        estimated_speed_kmh=70,
        reference_speed_limit_kmh=50,
        speed_limit_provenance="OSM_EXPLICIT",
        match_quality="MEDIUM",
    )
    city_visit = GeographicEvent(
        event_id=uuid4(),
        event_type="CITY_VISIT",
        driver_id=driver_id,
        geographic_provider_id="test-provider",
        geographic_provider_version="2.0",
        geographic_enrichment_version="3.0",
        osm_pbf_checksum=checksum,
        started_at=event_time,
        ended_at=event_time + timedelta(minutes=1),
        place=PlaceReference(
            osm_node_id=123,
            osm_relation_id=456,
            evidence_type="OSM_ADMIN_BOUNDARY",
            name="Astana",
            place_type="city",
            latitude=51.1694,
            longitude=71.4491,
            distance_meters=120,
        ),
    )
    city_proximity = GeographicEvent(
        event_id=uuid4(),
        event_type="CITY_PROXIMITY",
        driver_id=driver_id,
        geographic_provider_id="test-provider",
        geographic_provider_version="2.0",
        geographic_enrichment_version="3.0",
        osm_pbf_checksum=checksum,
        started_at=event_time,
        ended_at=event_time + timedelta(minutes=1),
        place=PlaceReference(
            osm_node_id=123,
            osm_relation_id=None,
            evidence_type="SETTLEMENT_NODE_PROXIMITY",
            name="Astana",
            place_type="city",
            latitude=51.1694,
            longitude=71.4491,
            distance_meters=120,
        ),
    )
    geography = GeographicEnrichmentResult(
        provider_id="test-provider",
        provider_version="2.0",
        enrichment_version="3.0",
        osm_pbf_checksum=checksum,
        matched_intervals=(),
        events=(geographic_event, city_visit, city_proximity),
        provider_errors=(),
        eligible_interval_count=0,
        matched_interval_count=0,
        explicit_speed_limit_interval_count=0,
        place_reference_observation_count=0,
        place_observation_count=0,
        match_coverage=0,
        explicit_speed_limit_coverage=0,
        place_name_coverage=0,
        trace_request_count=0,
        trace_cache_hit_count=0,
    )

    enriched = enrich_analysis_result(
        analysis,
        _directory(driver_id),
        geography=geography,
    )
    document = next(
        item for item in enriched.documents
        if item.document_type == SemanticDocumentType.POSSIBLE_SPEEDING
    )

    assert document.metadata.match_quality == "MEDIUM"
    assert document.metadata.geographic_provider_id == "test-provider"
    assert document.metadata.geographic_provider_version == "2.0"
    assert document.metadata.geographic_enrichment_version == "3.0"
    assert document.metadata.osm_pbf_checksum == checksum
    assert event_time.isoformat() in document.content
    assert "DR-001 — Данияр Ахметов" in document.content
    visit_document = next(
        item for item in enriched.documents
        if item.document_type == SemanticDocumentType.CITY_VISIT
    )
    assert "inside the OSM administrative boundary" in visit_document.content
    assert f"from {event_time.isoformat()} through " in visit_document.content
    assert "from from " not in visit_document.content
    assert visit_document.metadata.place.osm_relation_id == 456
    proximity_document = next(
        item for item in enriched.documents
        if item.document_type == SemanticDocumentType.CITY_PROXIMITY
    )
    assert "from the settlement node." in proximity_document.content
    assert f"occurred from {event_time.isoformat()} through " in (
        proximity_document.content
    )


def test_hierarchical_chunking_links_only_immediate_parent_levels():
    driver_id = uuid4()
    document = enrich_analysis_result(
        _analysis(driver_id),
        _directory(driver_id),
    ).documents[0]
    start = document.metadata.historical_start_at
    end = document.metadata.historical_end_at
    event = document

    def parent(level):
        return event.model_copy(update={
            "document_id": uuid4(),
            "metadata": event.metadata.model_copy(update={
                "hierarchy_level": level,
                "historical_start_at": start,
                "historical_end_at": end,
                "parent_document_ids": (),
            }),
        })

    trip, day, period = parent("TRIP"), parent("DAY"), parent("DRIVER_PERIOD")
    arranged = HierarchicalBaselineChunkingStrategy().arrange(
        (event, trip, day, period)
    )
    by_id = {item.document_id: item for item in arranged}

    assert by_id[event.document_id].metadata.parent_document_ids == (trip.document_id,)
    assert by_id[trip.document_id].metadata.parent_document_ids == (day.document_id,)
    assert by_id[day.document_id].metadata.parent_document_ids == (period.document_id,)
    assert by_id[period.document_id].metadata.parent_document_ids == ()


def test_semantic_document_contract_covers_current_and_future_document_types():
    assert {item.value for item in SemanticDocumentType} == {
        "ATOMIC_EVENT",
        "MOVEMENT_SEGMENT",
        "STOP_EVENT",
        "OBSERVATION_GAP",
        "GPS_OUTLIER",
        "MOVEMENT",
        "STOP",
        "GPS_OBSERVATION_GAP",
        "POSSIBLE_SPEEDING",
        "CITY_VISIT",
        "GEOGRAPHIC_PLACE",
        "CITY_PROXIMITY",
        "TRIP_SUMMARY",
        "INFERRED_TRIP_SUMMARY",
        "DAILY_SUMMARY",
        "DRIVER_PERIOD_SUMMARY",
    }


def test_semantic_outputs_validate_against_contract_schemas():
    from jsonschema import Draft202012Validator, FormatChecker

    root = Path(__file__).resolve().parents[3]
    analysis = _analysis(uuid4())
    driver_id = analysis.events[0].driver_id
    result = enrich_analysis_result(analysis, _directory(driver_id))
    contracts = (
        (
            root / "contracts/schemas/semantic-document.schema.json",
            [document.model_dump(mode="json") for document in result.documents],
        ),
        (
            root / "contracts/schemas/semantic-corpus.schema.json",
            [
                result.metadata.model_dump(mode="json"),
                result.corpus_manifest.model_dump(mode="json"),
            ],
        ),
    )
    for schema_path, instances in contracts:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        assert all(validator.is_valid(instance) for instance in instances)


def test_base_export_removes_enrichment_from_an_older_identity_snapshot(tmp_path):
    analysis = _analysis(uuid4())
    for name in (
        "semantic-documents.jsonl",
        "enrichment-metadata.json",
        "corpus-manifest.json",
    ):
        (tmp_path / name).write_text("stale", encoding="utf-8")

    export_analysis_result(analysis, tmp_path)

    assert not any(
        (tmp_path / name).exists()
        for name in (
            "semantic-documents.jsonl",
            "enrichment-metadata.json",
            "corpus-manifest.json",
        )
    )
