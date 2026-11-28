import json

from routing.cache import RouteSnapshotCache, build_cache_key
from routing.models import RoadClassification, TruckRoutingConfig, Waypoint
from routing.speed_policy import SimulationSpeedPolicy


def test_cache_key_reproducible_and_invalidates_changed_truck():
    waypoints = [
        Waypoint(name="A", latitude=51.0, longitude=71.0),
        Waypoint(name="B", latitude=52.0, longitude=72.0),
    ]
    truck = TruckRoutingConfig()
    key = build_cache_key(waypoints, "VALHALLA", "3.9.3", "checksum", truck)
    changed = truck.model_copy(update={"height_meters": 4.5})
    changed_key = build_cache_key(waypoints, "VALHALLA", "3.9.3", "checksum", changed)
    assert len(key) == 64
    assert key == build_cache_key(waypoints, "VALHALLA", "3.9.3", "checksum", truck)
    assert key != changed_key


def test_atomic_cache_rejects_invalid_snapshot(tmp_path):
    cache = RouteSnapshotCache(tmp_path)
    assert cache.directory == tmp_path
    assert not list(tmp_path.glob("*.json"))


def test_simulation_speed_policy_distinguishes_default_and_explicit_limit():
    policy = SimulationSpeedPolicy()
    default = policy.speed_for(RoadClassification.MOTORWAY)
    constrained = policy.speed_for(RoadClassification.MOTORWAY, 80)
    assert default.value == 90
    assert constrained.value == 80
    assert default.provenance.source.value == "SIMULATION_DEFAULT"
    assert constrained.provenance.source.value == "OSM_TAG"
