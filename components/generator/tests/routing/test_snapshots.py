from datetime import datetime, timezone
from uuid import uuid4

import pytest

from routing.models import (
    RoadClassification,
    RoadSegment,
    RouteGeometryPoint,
    RouteLeg,
    RouteSnapshot,
    RouteValidationResult,
    RoutingProviderMetadata,
    TruckRoutingConfig,
    Waypoint,
)
from routing.snapshots import calculate_snapshot_checksum, lookup_route_position, validate_snapshot


def make_snapshot() -> RouteSnapshot:
    geometry = [
        RouteGeometryPoint(latitude=51.0, longitude=71.0),
        RouteGeometryPoint(latitude=51.01, longitude=71.01),
        RouteGeometryPoint(latitude=51.02, longitude=71.02),
    ]
    cumulative = [0.0, 1400.0, 2800.0]
    snapshot = RouteSnapshot(
        snapshot_id=uuid4(),
        route_name="test",
        waypoints=tuple([
            Waypoint(name="A", latitude=51.0, longitude=71.0),
            Waypoint(name="B", latitude=51.02, longitude=71.02),
        ]),
        truck_config=TruckRoutingConfig(),
        provider=RoutingProviderMetadata(
            name="VALHALLA",
            version="3.9.3",
            map_dataset_identity="test",
            map_dataset_checksum="abc",
        ),
        geometry=tuple(geometry),
        legs=(RouteLeg(
            leg_id="leg-1",
            start_waypoint_index=0,
            end_waypoint_index=1,
            geometry_index_start=0,
            geometry_index_end=2,
            start_distance_meters=0,
            end_distance_meters=2800,
        ),),
        road_segments=(RoadSegment(
            segment_id="segment-1",
            start_distance_meters=0,
            end_distance_meters=2800,
            geometry_index_start=0,
            geometry_index_end=2,
            length_meters=2800,
            normalized_class=RoadClassification.OTHER_ROAD,
        ),),
        cumulative_distances_meters=tuple(cumulative),
        total_distance_meters=2800,
        created_at=datetime.now(timezone.utc),
        validation=RouteValidationResult(valid=True),
        content_checksum="",
    )
    return snapshot.model_copy(update={"content_checksum": calculate_snapshot_checksum(snapshot)})


def test_snapshot_checksum_and_lookup_boundaries():
    snapshot = make_snapshot()
    assert validate_snapshot(snapshot)
    assert lookup_route_position(snapshot, 0)["latitude"] == 51.0
    assert lookup_route_position(snapshot, 2800)["latitude"] == 51.02


def test_snapshot_checksum_detects_tampering():
    snapshot = make_snapshot()
    tampered = snapshot.model_copy(update={"total_distance_meters": 9999})
    assert not validate_snapshot(tampered)


@pytest.mark.parametrize("distance", [-1, 2801])
def test_lookup_rejects_out_of_range_distance(distance):
    with pytest.raises(ValueError):
        lookup_route_position(make_snapshot(), distance)
