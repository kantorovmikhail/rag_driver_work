import bisect
import math

from pyproj import Geod

from .models import RouteGeometryPoint


geod = Geod(ellps="WGS84")


def decode_polyline(value: str, precision: int = 6) -> list[RouteGeometryPoint]:
    if not value:
        return []
    index = 0
    latitude = 0
    longitude = 0
    factor = 10 ** precision
    points: list[RouteGeometryPoint] = []
    while index < len(value):
        result = 0
        shift = 0
        while True:
            byte = ord(value[index]) - 63
            index += 1
            result |= (byte & 0x1F) << shift
            shift += 5
            if byte < 0x20:
                break
        latitude += (~(result >> 1) if result & 1 else result >> 1)

        result = 0
        shift = 0
        while True:
            byte = ord(value[index]) - 63
            index += 1
            result |= (byte & 0x1F) << shift
            shift += 5
            if byte < 0x20:
                break
        longitude += (~(result >> 1) if result & 1 else result >> 1)
        points.append(RouteGeometryPoint(
            latitude=latitude / factor,
            longitude=longitude / factor,
        ))
    return points


def geodesic_distance_meters(start: RouteGeometryPoint, end: RouteGeometryPoint) -> float:
    _, _, distance = geod.inv(start.longitude, start.latitude, end.longitude, end.latitude)
    return float(distance)


def cumulative_distances(points: list[RouteGeometryPoint]) -> list[float]:
    distances = [0.0]
    for start, end in zip(points, points[1:]):
        distances.append(distances[-1] + geodesic_distance_meters(start, end))
    return distances


def interpolate_point(
    points: list[RouteGeometryPoint],
    cumulative: list[float],
    distance_meters: float,
) -> tuple[RouteGeometryPoint, int]:
    if distance_meters < 0:
        raise ValueError("distance_meters must be non-negative")
    if not points or not cumulative or len(points) != len(cumulative):
        raise ValueError("geometry and cumulative distances must contain matching points")
    total = cumulative[-1]
    if distance_meters > total:
        raise ValueError("distance_meters exceeds total route length")
    if distance_meters == 0:
        return points[0], 0
    if distance_meters == total:
        return points[-1], len(points) - 1

    index = bisect.bisect_right(cumulative, distance_meters)
    index = max(1, min(index, len(points) - 1))
    start_index = index - 1
    segment_length = cumulative[index] - cumulative[start_index]
    if segment_length == 0:
        return points[start_index], start_index
    ratio = (distance_meters - cumulative[start_index]) / segment_length
    start = points[start_index]
    end = points[index]
    lon1, lat1 = math.radians(start.longitude), math.radians(start.latitude)
    lon2, lat2 = math.radians(end.longitude), math.radians(end.latitude)
    delta_lon = lon2 - lon1
    delta_lat = lat2 - lat1
    a = math.sin(delta_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    angle = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a)))
    if angle == 0:
        latitude, longitude = start.latitude, start.longitude
    else:
        sin_angle = math.sin(angle)
        scale1 = math.sin((1 - ratio) * angle) / sin_angle
        scale2 = math.sin(ratio * angle) / sin_angle
        x = scale1 * math.cos(lat1) * math.cos(lon1) + scale2 * math.cos(lat2) * math.cos(lon2)
        y = scale1 * math.cos(lat1) * math.sin(lon1) + scale2 * math.cos(lat2) * math.sin(lon2)
        z = scale1 * math.sin(lat1) + scale2 * math.sin(lat2)
        latitude = math.degrees(math.atan2(z, math.sqrt(x * x + y * y)))
        longitude = math.degrees(math.atan2(y, x))
    return RouteGeometryPoint(latitude=latitude, longitude=longitude), start_index
