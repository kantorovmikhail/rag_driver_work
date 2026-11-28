from pyproj import Geod

WGS84 = Geod(ellps="WGS84")


def geodesic_distance_and_bearing(
    start_latitude: float,
    start_longitude: float,
    end_latitude: float,
    end_longitude: float,
) -> tuple[float, float | None]:
    if start_latitude == end_latitude and start_longitude == end_longitude:
        return 0.0, None
    forward_azimuth, _, distance_meters = WGS84.inv(
        start_longitude,
        start_latitude,
        end_longitude,
        end_latitude,
    )
    return distance_meters, forward_azimuth % 360


def displacement_speed_kmh(distance_meters: float, elapsed_seconds: float) -> float:
    if elapsed_seconds <= 0:
        raise ValueError("elapsed_seconds must be positive")
    return distance_meters / elapsed_seconds * 3.6
