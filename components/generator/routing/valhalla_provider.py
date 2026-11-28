import time
import os
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from .geometry import cumulative_distances, decode_polyline, geodesic_distance_meters
from .models import (
    AttributeSource,
    RoadSegment,
    RouteGeometryPoint,
    RouteLeg,
    RouteSnapshot,
    RouteValidationIssue,
    RouteValidationResult,
    RoutingProviderMetadata,
    TruckRoutingConfig,
    Waypoint,
)
from .provider import RoutingProvider
from .road_attributes import classify_road, normalized_attribute, unknown_attribute
from .snapshots import calculate_snapshot_checksum
from .osm_index import OSMWayIndex
from .trace_normalization import classify_trace_edge


class RoutingProviderError(RuntimeError):
    pass


class ValhallaRoutingProvider(RoutingProvider):
    def __init__(
        self,
        endpoint: str = "http://routing:8002",
        timeout_seconds: float = 30.0,
        retries: int = 2,
        map_dataset_identity: str = "geofabrik:kazakhstan",
        map_dataset_checksum: str = "UNKNOWN",
        provider_version: str = "3.9.3",
        osm_pbf_path: str | None = None,
        osm_index_path: str | None = None,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.retries = retries
        self.map_dataset_identity = map_dataset_identity
        self.map_dataset_checksum = map_dataset_checksum
        self.provider_version = provider_version
        self.osm_pbf_path = osm_pbf_path
        self.osm_index_path = osm_index_path

    def health_check(self) -> bool:
        try:
            response = httpx.get(
                f"{self.endpoint}/status",
                timeout=min(self.timeout_seconds, 5.0),
            )
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    def capabilities(self) -> dict[str, object]:
        return {
            "provider": "VALHALLA",
            "provider_version": self.provider_version,
            "truck_profile": True,
            "road_attributes": "partial",
            "trace_attributes": True,
            "map_matching": True,
            "straight_line_fallback": False,
        }

    def _request(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                response = httpx.post(
                    f"{self.endpoint}{path}",
                    json=payload,
                    timeout=self.timeout_seconds,
                )
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_error = RoutingProviderError(
                        f"Valhalla transient HTTP {response.status_code}: {response.text[:500]}"
                    )
                    if attempt < self.retries:
                        time.sleep(0.25 * (attempt + 1))
                        continue
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise RoutingProviderError("Valhalla returned a non-object JSON response")
                if data.get("error"):
                    raise RoutingProviderError(str(data["error"]))
                return data
            except httpx.TimeoutException as exc:
                last_error = RoutingProviderError(f"Valhalla request timed out: {exc}")
            except httpx.ConnectError as exc:
                last_error = RoutingProviderError(f"Valhalla connection failed: {exc}")
            except httpx.HTTPStatusError as exc:
                raise RoutingProviderError(
                    f"Valhalla rejected the route request "
                    f"(HTTP {exc.response.status_code}): {exc.response.text[:500]}"
                ) from exc
            if attempt < self.retries:
                time.sleep(0.25 * (attempt + 1))
        raise last_error or RoutingProviderError("Valhalla request failed")

    def build_route(
        self,
        route_name: str,
        waypoints: list[Waypoint],
        truck: TruckRoutingConfig,
    ) -> RouteSnapshot:
        if len(waypoints) < 2:
            raise RoutingProviderError("A route requires at least two waypoints")

        merged_geometry: list[RouteGeometryPoint] = []
        legs: list[RouteLeg] = []
        road_segments: list[RoadSegment] = []
        estimated_duration = 0.0
        edge_records: list[tuple[int, dict[str, object]]] = []

        for index in range(len(waypoints) - 1):
            start = waypoints[index]
            end = waypoints[index + 1]
            payload = {
                "locations": [
                    {"lat": start.latitude, "lon": start.longitude},
                    {"lat": end.latitude, "lon": end.longitude},
                ],
                "costing": "truck",
                "costing_options": {
                    "truck": {
                        "weight": truck.gross_vehicle_weight_tonnes,
                        "height": truck.height_meters,
                        "width": truck.width_meters,
                        "length": truck.length_meters,
                        "axle_load": truck.axle_load_tonnes,
                    }
                },
                "units": "kilometers",
                "shape_match": "edge_walk",
            }
            try:
                data = self._request("/route", payload)
            except RoutingProviderError as exc:
                raise RoutingProviderError(
                    f"Unrouteable leg {index + 1}: "
                    f"{start.name} -> {end.name}: {exc}"
                ) from exc
            trip = data.get("trip")
            if not isinstance(trip, dict):
                raise RoutingProviderError("Valhalla route response omitted trip")
            response_legs = trip.get("legs")
            if not isinstance(response_legs, list) or len(response_legs) != 1:
                raise RoutingProviderError("Valhalla returned an invalid route leg count")
            leg_data = response_legs[0]
            encoded_shape = leg_data.get("shape")
            if not isinstance(encoded_shape, str):
                raise RoutingProviderError("Valhalla route leg omitted encoded shape")
            leg_geometry = decode_polyline(encoded_shape, precision=6)
            if len(leg_geometry) < 2:
                raise RoutingProviderError("Valhalla route leg has fewer than two geometry points")

            leg_geometry_start = len(merged_geometry)
            if merged_geometry:
                distance = geodesic_distance_meters(merged_geometry[-1], leg_geometry[0])
                if distance > 50.0:
                    raise RoutingProviderError(
                        f"Route leg discontinuity exceeds 50 m ({distance:.1f} m)"
                    )
                if geodesic_distance_meters(merged_geometry[-1], leg_geometry[0]) <= 0.01:
                    leg_geometry = leg_geometry[1:]
            merged_geometry.extend(leg_geometry)

            leg_start_distance = cumulative_distances(merged_geometry[: leg_geometry_start + 1])[-1] if leg_geometry_start else 0.0
            cumulative = cumulative_distances(merged_geometry)
            leg_end_distance = cumulative[-1]

            legs.append(RouteLeg(
                leg_id=f"leg-{index + 1}",
                start_waypoint_index=index,
                end_waypoint_index=index + 1,
                geometry_index_start=leg_geometry_start,
                geometry_index_end=len(merged_geometry) - 1,
                start_distance_meters=leg_start_distance,
                end_distance_meters=leg_end_distance,
            ))

            summary = leg_data.get("summary")
            if isinstance(summary, dict):
                estimated_duration += float(summary.get("time", 0.0))
            try:
                trace = self._trace_attributes_for_geometry(
                    leg_geometry,
                    truck,
                )
                trace_edges = trace.get("edges")
                if not isinstance(trace_edges, list):
                    raise RoutingProviderError("Valhalla trace_attributes omitted edges")
                for edge in trace_edges:
                    if isinstance(edge, dict):
                        edge_records.append((leg_geometry_start, edge))
            except RoutingProviderError as exc:
                raise RoutingProviderError(
                    f"Trace attribute failure for leg {index + 1}: "
                    f"{start.name} -> {end.name}: {exc}"
                ) from exc

        if not merged_geometry:
            raise RoutingProviderError("Valhalla produced no route geometry")
        cumulative = cumulative_distances(merged_geometry)
        osm_tags_by_way: dict[int, dict[str, str]] = {}
        if edge_records and self.osm_pbf_path:
            way_ids = [
                int(edge["way_id"])
                for _, edge in edge_records
                if isinstance(edge.get("way_id"), (int, float))
            ]
            if way_ids:
                index_path = self.osm_index_path or "/tmp/kazakhstan-way-tags.sqlite"
                osm_index = OSMWayIndex(index_path)
                try:
                    osm_tags_by_way = osm_index.build_missing(self.osm_pbf_path, way_ids)
                finally:
                    osm_index.close()

        for edge_offset, edge in edge_records:
            try:
                begin = edge_offset + int(edge.get("begin_shape_index", 0))
                end = edge_offset + int(edge.get("end_shape_index", begin))
            except (TypeError, ValueError):
                continue
            begin = min(max(begin, 0), len(merged_geometry) - 1)
            end = min(max(end, begin), len(merged_geometry) - 1)
            if end <= begin:
                continue
            way_id = edge.get("way_id")
            osm_tags = osm_tags_by_way.get(int(way_id)) if isinstance(way_id, (int, float)) else None
            classification, attributes = classify_trace_edge(edge, osm_tags)
            provider_class = edge.get("road_class")
            start_distance = cumulative[begin]
            end_distance = cumulative[end]
            road_segments.append(RoadSegment(
                segment_id=f"segment-{len(road_segments) + 1}",
                start_distance_meters=start_distance,
                end_distance_meters=end_distance,
                geometry_index_start=begin,
                geometry_index_end=end,
                length_meters=end_distance - start_distance,
                original_provider_class=str(provider_class) if provider_class is not None else None,
                normalized_class=classification,
                attributes=attributes,
            ))

        if len(road_segments) == 0:
            road_segments.append(RoadSegment(
                segment_id="segment-1",
                start_distance_meters=0.0,
                end_distance_meters=cumulative[-1],
                geometry_index_start=0,
                geometry_index_end=len(merged_geometry) - 1,
                length_meters=cumulative[-1],
                normalized_class=RoadClassification.UNKNOWN,
                attributes={"road_class": unknown_attribute("road_class")},
            ))

        issues: list[RouteValidationIssue] = []
        for leg in legs:
            if leg.end_distance_meters < leg.start_distance_meters:
                issues.append(RouteValidationIssue(
                    code="INVALID_LEG_DISTANCE",
                    message=f"{leg.leg_id} has a reversed distance range",
                    severity="error",
                ))
        if not cumulative or cumulative[-1] <= 0:
            issues.append(RouteValidationIssue(
                code="ZERO_ROUTE_DISTANCE",
                message="The route has no positive geodesic distance",
                severity="error",
            ))
        snapshot = RouteSnapshot(
            snapshot_id=uuid4(),
            route_name=route_name,
            waypoints=tuple(waypoints),
            truck_config=truck,
            provider=RoutingProviderMetadata(
                name="VALHALLA",
                version=self.provider_version,
                map_dataset_identity=self.map_dataset_identity,
                map_dataset_checksum=self.map_dataset_checksum,
            ),
            geometry=tuple(merged_geometry),
            legs=tuple(legs),
            road_segments=tuple(road_segments),
            cumulative_distances_meters=tuple(cumulative),
            total_distance_meters=cumulative[-1],
            provider_estimated_duration_seconds=estimated_duration or None,
            created_at=datetime.now(timezone.utc),
            validation=RouteValidationResult(valid=not issues, issues=tuple(issues)),
        )
        checksum = calculate_snapshot_checksum(snapshot)
        return snapshot.model_copy(update={"content_checksum": checksum})

    @staticmethod
    def _encode_polyline(points: list[RouteGeometryPoint]) -> str:
        factor = 1_000_000
        result: list[str] = []
        last_latitude = 0
        last_longitude = 0
        for point in points:
            latitude = round(point.latitude * factor)
            longitude = round(point.longitude * factor)
            for value in (latitude - last_latitude, longitude - last_longitude):
                encoded = ~(value << 1) if value < 0 else value << 1
                while encoded >= 0x20:
                    result.append(chr((0x20 | (encoded & 0x1F)) + 63))
                    encoded >>= 5
                result.append(chr(encoded + 63))
            last_latitude = latitude
            last_longitude = longitude
        return "".join(result)

    def _trace_attributes_for_geometry(
        self,
        geometry: list[RouteGeometryPoint],
        truck: TruckRoutingConfig,
    ) -> dict[str, object]:
        if len(geometry) < 2:
            raise RoutingProviderError("trace_attributes needs at least two geometry points")

        cumulative = cumulative_distances(geometry)
        chunk_starts = [0]
        next_start = 0
        for index, distance in enumerate(cumulative):
            if distance - cumulative[chunk_starts[-1]] >= 400_000 and index > chunk_starts[-1]:
                chunk_starts.append(index)
                next_start = index
        if chunk_starts[-1] != len(geometry) - 1:
            chunk_starts.append(len(geometry) - 1)

        all_edges: list[dict[str, object]] = []
        previous_chunk_end = 0
        for chunk_number in range(len(chunk_starts) - 1):
            start_index = chunk_starts[chunk_number]
            end_index = chunk_starts[chunk_number + 1]
            if end_index == len(geometry):
                chunk_geometry = geometry[start_index:]
            else:
                chunk_geometry = geometry[start_index:end_index + 1]
            if len(chunk_geometry) < 2:
                continue

            payload = {
                "encoded_polyline": self._encode_polyline(chunk_geometry),
                "shape_match": "edge_walk",
                "costing": "truck",
                "costing_options": {
                    "truck": {
                        "weight": truck.gross_vehicle_weight_tonnes,
                        "height": truck.height_meters,
                        "width": truck.width_meters,
                        "length": truck.length_meters,
                        "axle_load": truck.axle_load_tonnes,
                    }
                },
                "filters": {
                    "attributes": [
                        "edge.id",
                        "edge.way_id",
                        "edge.road_class",
                        "edge.names",
                        "edge.length",
                        "edge.speed",
                        "edge.speed_limit",
                        "edge.truck_speed",
                        "edge.begin_shape_index",
                        "edge.end_shape_index",
                        "edge.lane_count",
                        "edge.surface",
                        "edge.use",
                        "edge.density",
                        "edge.bridge",
                        "edge.tunnel",
                        "edge.toll",
                        "shape",
                    ]
                },
            }
            data = self._request("/trace_attributes", payload)
            trace_edges = data.get("edges")
            trace_shape = data.get("shape")
            if not isinstance(trace_edges, list) or not isinstance(trace_shape, str):
                raise RoutingProviderError("Valhalla trace_attributes omitted edges or shape")
            trace_geometry = decode_polyline(trace_shape, precision=6)
            shape_delta = abs(len(trace_geometry) - len(chunk_geometry))
            if shape_delta > max(2, int(len(chunk_geometry) * 0.05)):
                raise RoutingProviderError(
                    "trace_attributes shape is not aligned with route chunk "
                    f"({len(trace_geometry)} != {len(chunk_geometry)})"
                )
            if geodesic_distance_meters(trace_geometry[0], chunk_geometry[0]) > 1.0:
                raise RoutingProviderError("trace_attributes chunk start differs from route geometry")
            if geodesic_distance_meters(trace_geometry[-1], chunk_geometry[-1]) > 1.0:
                raise RoutingProviderError("trace_attributes chunk end differs from route geometry")

            for edge in trace_edges:
                if not isinstance(edge, dict):
                    continue
                try:
                    begin = int(edge.get("begin_shape_index", 0))
                    end = int(edge.get("end_shape_index", begin))
                except (TypeError, ValueError):
                    continue
                trace_last_index = max(len(trace_geometry) - 1, 1)
                route_last_index = max(len(chunk_geometry) - 1, 1)
                begin = round(begin * route_last_index / trace_last_index)
                end = round(end * route_last_index / trace_last_index)
                copied = dict(edge)
                copied["begin_shape_index"] = start_index + begin
                copied["end_shape_index"] = start_index + end
                all_edges.append(copied)
            previous_chunk_end = end_index

        if not all_edges:
            raise RoutingProviderError("Valhalla trace_attributes returned no edges")
        all_edges.sort(
            key=lambda edge: (
                int(edge.get("begin_shape_index", 0)),
                int(edge.get("end_shape_index", 0)),
            )
        )
        return {"edges": all_edges, "shape": self._encode_polyline(geometry)}

    def get_route_attributes(self, snapshot: RouteSnapshot) -> dict[str, object]:
        if len(snapshot.geometry) < 2:
            raise RoutingProviderError("A snapshot needs at least two geometry points")
        return self._trace_attributes_for_geometry(
            list(snapshot.geometry),
            snapshot.truck_config,
        )
