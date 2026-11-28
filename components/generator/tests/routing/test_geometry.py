import pytest

from routing.geometry import cumulative_distances, decode_polyline, geodesic_distance_meters
from routing.models import RouteGeometryPoint


def test_polyline_decoding_preserves_coordinate_order():
    points = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
    assert len(points) == 3
    assert points[0].latitude == pytest.approx(38.5)
    assert points[0].longitude == pytest.approx(-120.2)


def test_geodesic_distance_uses_meters():
    astana = RouteGeometryPoint(latitude=51.169392, longitude=71.449074)
    karaganda = RouteGeometryPoint(latitude=49.8047, longitude=73.1094)
    distance = geodesic_distance_meters(astana, karaganda)
    assert 180_000 < distance < 210_000


def test_duplicate_consecutive_points_do_not_increase_distance():
    points = [
        RouteGeometryPoint(latitude=51.0, longitude=71.0),
        RouteGeometryPoint(latitude=51.0, longitude=71.0),
        RouteGeometryPoint(latitude=51.1, longitude=71.1),
    ]
    cumulative = cumulative_distances(points)
    assert cumulative[0] == 0
    assert cumulative[1] == 0
    assert cumulative[2] > 10_000
