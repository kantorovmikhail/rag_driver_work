import hashlib
import json
import bisect
from pathlib import Path

from pydantic import TypeAdapter

from .models import RouteSnapshot


_LOOKUP_CACHE: dict[str, tuple[tuple[float, ...], tuple[float, ...]]] = {}


def _lookup_starts(snapshot: RouteSnapshot) -> tuple[tuple[float, ...], tuple[float, ...]]:
    key = f"{snapshot.snapshot_id}:{snapshot.content_checksum}"
    cached = _LOOKUP_CACHE.get(key)
    if cached is not None:
        return cached
    leg_starts = tuple(candidate.start_distance_meters for candidate in snapshot.legs)
    segment_starts = tuple(candidate.start_distance_meters for candidate in snapshot.road_segments)
    cached = (leg_starts, segment_starts)
    _LOOKUP_CACHE[key] = cached
    return cached


def canonical_snapshot_payload(snapshot: RouteSnapshot) -> dict[str, object]:
    payload = snapshot.model_dump(mode="json")
    payload["content_checksum"] = ""
    return payload


def calculate_snapshot_checksum(snapshot: RouteSnapshot) -> str:
    canonical = json.dumps(
        canonical_snapshot_payload(snapshot),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_snapshot(snapshot: RouteSnapshot) -> bool:
    if snapshot.content_checksum:
        if calculate_snapshot_checksum(snapshot) != snapshot.content_checksum:
            return False
    if snapshot.total_distance_meters <= 0:
        return False
    if len(snapshot.cumulative_distances_meters) != len(snapshot.geometry):
        return False
    if snapshot.cumulative_distances_meters[-1] != snapshot.total_distance_meters:
        return False
    return snapshot.validation.valid


def load_snapshot(path: Path) -> RouteSnapshot:
    snapshot = TypeAdapter(RouteSnapshot).validate_json(path.read_bytes())
    if not validate_snapshot(snapshot):
        raise ValueError(f"Invalid or tampered route snapshot: {path}")
    return snapshot


def lookup_route_position(
    snapshot: RouteSnapshot,
    distance_meters: float,
) -> dict[str, object]:
    from .geometry import interpolate_point

    if distance_meters < 0:
        raise ValueError("distance_meters must be non-negative")
    if distance_meters > snapshot.total_distance_meters:
        raise ValueError("distance_meters exceeds total route length")
    points = list(snapshot.geometry)
    point, geometry_index = interpolate_point(
        points,
        list(snapshot.cumulative_distances_meters),
        distance_meters,
    )
    leg_starts, segment_starts = _lookup_starts(snapshot)
    leg_index = bisect.bisect_right(leg_starts, distance_meters) - 1
    leg = snapshot.legs[leg_index] if 0 <= leg_index < len(snapshot.legs) else None
    if leg is not None and not (
        leg.start_distance_meters <= distance_meters <= leg.end_distance_meters
    ):
        leg = None
    segment_index = bisect.bisect_right(segment_starts, distance_meters) - 1
    segment = snapshot.road_segments[segment_index] if 0 <= segment_index < len(snapshot.road_segments) else None
    if segment is not None and not (
        segment.start_distance_meters <= distance_meters <= segment.end_distance_meters
    ):
        segment = None
    return {
        "latitude": point.latitude,
        "longitude": point.longitude,
        "geometry_index": geometry_index,
        "route_leg": leg,
        "road_segment": segment,
        "distance_remaining_meters": snapshot.total_distance_meters - distance_meters,
        "road_attributes": segment.attributes if segment else {},
    }
