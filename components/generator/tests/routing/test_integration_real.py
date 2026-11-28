import os

import pytest

from routing.valhalla_provider import ValhallaRoutingProvider


pytestmark = pytest.mark.integration


@pytest.mark.skipif(
    os.getenv("RUN_VALHALLA_INTEGRATION") != "1",
    reason="Set RUN_VALHALLA_INTEGRATION=1 and start the routing Compose service",
)
def test_real_short_route():
    provider = ValhallaRoutingProvider(
        endpoint=os.getenv("ROUTING_ENDPOINT", "http://127.0.0.1:8002"),
    )
    assert provider.health_check()
    from routing.models import TruckRoutingConfig, Waypoint

    snapshot = provider.build_route(
        "integration-short",
        [
            Waypoint(name="Astana", latitude=51.169392, longitude=71.449074),
            Waypoint(name="Karaganda", latitude=49.8047, longitude=73.1094),
        ],
        TruckRoutingConfig(),
    )
    assert snapshot.total_distance_meters > 200_000
    assert len(snapshot.geometry) >= 2
    assert len(snapshot.road_segments) > 1
