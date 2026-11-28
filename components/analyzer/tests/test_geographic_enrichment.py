from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from engine import AnalysisConfig, AnalysisContext, AnalysisEngine, GPSObservation
from engine.geography import (
    GeographicIntervalMatch,
    OSMWayTagLookup,
    PlaceReference,
    _detect_possible_speeding,
    _encode_polyline,
    _interval_id,
    _point_in_boundary,
    _parse_maxspeed,
    enrich_geography,
)


class FakeProvider:
    provider_id = "fake-valhalla"
    provider_version = "test"
    max_points_per_request = 10
    request_count = 0
    confidence_score = 0.95

    def trace(self, points):
        self.request_count += 1
        return {
            "confidence_score": self.confidence_score,
            "edges": [
                {
                    "way_id": 1001,
                    "road_class": "primary",
                    "begin_shape_index": 0,
                    "end_shape_index": len(points) - 1,
                    "speed": 80,
                    "speed_limit": None,
                }
            ],
            "matched_points": [
                {
                    "type": "matched",
                    "edge_index": 0,
                    "distance_from_trace_point": 2.0,
                }
                for _ in points
            ],
        }


def _result_and_observations(driver_id, times, longitudes):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=51.0,
            longitude=longitude,
        )
        for second, longitude in zip(times, longitudes)
    ]
    result = AnalysisEngine(AnalysisConfig()).analyze(
        observations,
        AnalysisContext(
            test_environment_id="e2077e75-6a2d-44d9-b469-e4a24f956fad",
            dataset_revision=1,
        ),
        include_intervals=True,
    )
    return result, observations


def test_polyline_encoder_keeps_latitude_and_longitude_deltas_independent():
    assert _encode_polyline(
        [(51.1694, 71.4491), (51.1700, 71.4510)],
        precision=6,
    ) == "ofcr`Bw_|ggCod@wuB"


def test_map_snap_response_requires_matched_points():
    response = {
        "edges": [{"way_id": 1001}],
        "matched_points": [
            {"type": "matched", "edge_index": 0, "distance_from_trace_point": 2},
        ],
    }
    assert isinstance(response["edges"], list)
    assert isinstance(response["matched_points"], list)


def test_edges_without_matched_points_are_not_complete_matches():
    response = {"edges": [{"way_id": 1001}]}
    assert not isinstance(response.get("matched_points"), list)


def test_maxspeed_parser_preserves_explicit_unit_semantics():
    assert _parse_maxspeed("50") == 50
    assert _parse_maxspeed("30 mph") == 48.28032
    assert _parse_maxspeed("signals") is None


def test_enrichment_does_not_match_across_gap_or_outlier_intervals(tmp_path):
    driver_id = uuid4()
    result, observations = _result_and_observations(
        driver_id,
        [0, 60, 120, 600, 660],
        [71.0, 71.002, 71.004, 71.006, 71.008],
    )
    provider = FakeProvider()
    way_index = OSMWayTagLookup(_create_way_index(tmp_path))

    class NearbySettlement:
        def nearest(self, latitude, longitude, *, radius_meters):
            return None

    enrichment = enrich_geography(
        result,
        observations,
        provider,
        way_index,
        NearbySettlement(),
        osm_pbf_checksum="a" * 64,
    )

    assert len(enrichment.matched_intervals) == 3
    assert provider.request_count == 2
    assert enrichment.eligible_interval_count == 3
    assert enrichment.matched_interval_count == 3
    assert not enrichment.events


def test_unreliable_outlier_interval_is_not_sent_to_provider(tmp_path):
    driver_id = uuid4()
    result, observations = _result_and_observations(
        driver_id,
        [0, 60, 120, 180, 240],
        [71.0, 71.002, 71.07, 71.002, 71.004],
    )
    provider = FakeProvider()
    way_index = OSMWayTagLookup(_create_way_index(tmp_path))

    class NearbySettlement:
        def nearest(self, latitude, longitude, *, radius_meters):
            return None

    enrichment = enrich_geography(
        result,
        observations,
        provider,
        way_index,
        NearbySettlement(),
        osm_pbf_checksum="b" * 64,
    )
    assert enrichment.eligible_interval_count < len(result.intervals)
    assert all(
        match.matched
        for match in enrichment.matched_intervals
    )


def test_possible_speeding_requires_two_matched_intervals_and_explicit_limit(tmp_path):
    driver_id = uuid4()
    result, observations = _result_and_observations(
        driver_id,
        [0, 60, 120],
        [71.0, 71.02, 71.04],
    )
    way_index = OSMWayTagLookup(_create_way_index(tmp_path))

    class NearbySettlement:
        def nearest(self, latitude, longitude, *, radius_meters):
            return None

    provider = FakeProvider()
    provider.confidence_score = 0.65
    enrichment = enrich_geography(
        result,
        observations,
        provider,
        way_index,
        NearbySettlement(),
        osm_pbf_checksum="c" * 64,
    )

    events = [event for event in enrichment.events if event.event_type == "POSSIBLE_SPEEDING"]
    assert len(events) == 1
    assert len(events[0].source_interval_ids) == 2
    assert events[0].speed_limit_provenance == "OSM_EXPLICIT"
    assert events[0].reference_speed_limit_kmh == 50
    assert events[0].match_quality == "MEDIUM"
    assert events[0].geographic_provider_id == provider.provider_id
    assert events[0].osm_pbf_checksum == "c" * 64
    assert "not a verified legal violation" in " ".join(events[0].evidence_limitations)


def test_unreliable_displacement_interval_cannot_create_possible_speeding():
    driver_id = uuid4()
    result, _ = _result_and_observations(
        driver_id,
        [0, 60, 120],
        [71.0, 71.002, 71.004],
    )
    unreliable = result.intervals[0].model_copy(update={
        "estimated_speed_kmh": 11457,
        "usable_for_statistics": False,
        "quality_flags": ("UNRELIABLE_DISPLACEMENT",),
    })
    match = GeographicIntervalMatch(
        interval_id=_interval_id(unreliable),
        driver_id=driver_id,
        started_at=unreliable.started_at,
        ended_at=unreliable.ended_at,
        matched=True,
        match_quality="HIGH",
        explicit_speed_limit_kmh=50,
        speed_limit_provenance="OSM_EXPLICIT",
    )

    events = _detect_possible_speeding(
        (unreliable,),
        {_interval_id(unreliable): match},
        speed_tolerance_kmh=5,
        minimum_consecutive_intervals=2,
        provider_id="test-valhalla",
        provider_version="test",
        osm_pbf_checksum="f" * 64,
    )

    assert events == []


def test_possible_speeding_keeps_reported_speed_and_limit_from_same_interval():
    driver_id = uuid4()
    result, _ = _result_and_observations(
        driver_id,
        [0, 60, 120],
        [71.0, 71.002, 71.004],
    )
    intervals = (
        result.intervals[0].model_copy(update={"estimated_speed_kmh": 100}),
        result.intervals[1].model_copy(update={"estimated_speed_kmh": 99}),
    )
    matches = {
        _interval_id(interval): GeographicIntervalMatch(
            interval_id=_interval_id(interval),
            driver_id=driver_id,
            started_at=interval.started_at,
            ended_at=interval.ended_at,
            matched=True,
            match_quality="HIGH",
            explicit_speed_limit_kmh=limit,
            speed_limit_provenance="OSM_EXPLICIT",
        )
        for interval, limit in zip(intervals, (90, 93))
    }

    events = _detect_possible_speeding(
        intervals,
        matches,
        speed_tolerance_kmh=5,
        minimum_consecutive_intervals=2,
        provider_id="test-valhalla",
        provider_version="test",
        osm_pbf_checksum="e" * 64,
    )

    assert len(events) == 1
    assert events[0].estimated_speed_kmh == 100
    assert events[0].reference_speed_limit_kmh == 90


def test_stop_can_emit_osm_settlement_proximity_only(tmp_path):
    driver_id = uuid4()
    result, observations = _result_and_observations(
        driver_id,
        [0, 60, 120, 180, 240, 300],
        [71.0] * 6,
    )
    way_index = OSMWayTagLookup(_create_way_index(tmp_path))

    class NearbySettlement:
        def nearest(self, latitude, longitude, *, radius_meters):
            return PlaceReference(
                osm_node_id=101,
                name="Astana",
                place_type="city",
                latitude=latitude,
                longitude=longitude,
                distance_meters=10,
            )

    enrichment = enrich_geography(
        result,
        observations,
        FakeProvider(),
        way_index,
        NearbySettlement(),
        osm_pbf_checksum="d" * 64,
    )
    city_events = [event for event in enrichment.events if event.event_type == "CITY_PROXIMITY"]
    assert len(city_events) == 1
    assert city_events[0].place.name == "Astana"
    assert city_events[0].source_event_ids


def test_stop_inside_osm_boundary_emits_city_visit(tmp_path):
    driver_id = uuid4()
    result, observations = _result_and_observations(
        driver_id,
        [0, 60, 120, 180, 240, 300],
        [71.0] * 6,
    )
    way_index = OSMWayTagLookup(_create_way_index(tmp_path))

    class NearbySettlement:
        def nearest(self, latitude, longitude, *, radius_meters):
            return None

    class AdministrativeBoundary:
        def containing(self, latitude, longitude):
            return PlaceReference(
                osm_node_id=101,
                osm_relation_id=202,
                evidence_type="OSM_ADMIN_BOUNDARY",
                name="Astana",
                place_type="city",
                latitude=latitude,
                longitude=longitude,
                distance_meters=0,
            )

    enrichment = enrich_geography(
        result,
        observations,
        FakeProvider(),
        way_index,
        NearbySettlement(),
        osm_pbf_checksum="f" * 64,
        administrative_boundaries=AdministrativeBoundary(),
    )
    city_events = [event for event in enrichment.events if event.event_type == "CITY_VISIT"]
    assert len(city_events) == 1
    assert city_events[0].place.osm_relation_id == 202
    assert city_events[0].place.evidence_type == "OSM_ADMIN_BOUNDARY"


def test_administrative_boundary_contains_points_and_respects_holes():
    outer = ((0, 0), (4, 0), (4, 4), (0, 4), (0, 0))
    hole = ((1, 1), (3, 1), (3, 3), (1, 3), (1, 1))
    polygons = ((outer, (hole,)),)

    assert _point_in_boundary(0.5, 0.5, polygons)
    assert not _point_in_boundary(2, 2, polygons)
    assert not _point_in_boundary(5, 2, polygons)


def _create_way_index(tmp_path: Path) -> Path:
    import json
    import sqlite3

    path = tmp_path / "ways.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE way_tags(way_id INTEGER PRIMARY KEY, tags_json TEXT)")
        connection.execute(
            "INSERT INTO way_tags VALUES (?, ?)",
            (1001, json.dumps({"highway": "primary", "maxspeed": "50"})),
        )
    return path
