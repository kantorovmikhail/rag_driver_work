from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
from math import floor
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, UUID, uuid5

from pyproj import Geod
from pydantic import BaseModel, ConfigDict, Field

from .models import AnalysisResult, GPSObservation, ObservationInterval


GEOGRAPHIC_PROVIDER_ID = "valhalla-trace-attributes"
GEOGRAPHIC_PROVIDER_VERSION = "1.0.0"
GEOGRAPHIC_ENRICHMENT_VERSION = "1.1.0"
OSM_TAG_SCHEMA_VERSION = "1.0.0"
OSM_BOUNDARY_SCHEMA_VERSION = "1.0.0"
CITY_PROXIMITY_RADIUS_METERS = 25_000
MATCH_DISTANCE_LIMIT_METERS = 100
MIN_MATCH_CONFIDENCE = 0.5
MAX_TRACE_DISTANCE_METERS = 100_000
_GEOD = Geod(ellps="WGS84")


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GeographicEnrichmentProvider(Protocol):
    provider_id: str
    provider_version: str
    max_points_per_request: int

    def trace(self, points: Sequence[GPSObservation]) -> Mapping[str, object]: ...


class RoadReference(FrozenModel):
    way_id: int
    name: str | None = None
    road_class: str | None = None
    osm_highway: str | None = None
    explicit_speed_limit_kmh: float | None = Field(default=None, gt=0)
    speed_limit_source: Literal[
        "OSM_EXPLICIT", "MODELED", "EDUCATIONAL_REFERENCE", "UNKNOWN"
    ] = "UNKNOWN"
    raw_maxspeed: str | None = None
    modeled_speed_kmh: float | None = Field(default=None, gt=0)
    valhalla_speed_limit_kmh: float | None = Field(default=None, gt=0)


class GeographicIntervalMatch(FrozenModel):
    interval_id: str
    driver_id: UUID
    started_at: datetime
    ended_at: datetime
    matched: bool
    match_quality: Literal["HIGH", "MEDIUM", "LOW", "UNMATCHED"]
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    max_snap_distance_meters: float | None = Field(default=None, ge=0)
    roads: tuple[RoadReference, ...] = ()
    explicit_speed_limit_kmh: float | None = Field(default=None, gt=0)
    speed_limit_provenance: Literal[
        "OSM_EXPLICIT", "MODELED", "EDUCATIONAL_REFERENCE", "UNKNOWN"
    ] = "UNKNOWN"
    modeled_speed_kmh: float | None = Field(default=None, gt=0)


class PlaceReference(FrozenModel):
    osm_node_id: int
    osm_relation_id: int | None = None
    evidence_type: Literal["SETTLEMENT_NODE_PROXIMITY", "OSM_ADMIN_BOUNDARY"] = (
        "SETTLEMENT_NODE_PROXIMITY"
    )
    name: str
    place_type: str
    latitude: float
    longitude: float
    distance_meters: float = Field(ge=0)


class GeographicEvent(FrozenModel):
    event_id: UUID
    event_type: Literal["POSSIBLE_SPEEDING", "CITY_VISIT", "CITY_PROXIMITY"]
    driver_id: UUID
    geographic_provider_id: str
    geographic_provider_version: str
    geographic_enrichment_version: str
    osm_pbf_checksum: str
    started_at: datetime
    ended_at: datetime
    source_interval_ids: tuple[str, ...] = ()
    source_event_ids: tuple[UUID, ...] = ()
    estimated_speed_kmh: float | None = Field(default=None, ge=0)
    reference_speed_limit_kmh: float | None = Field(default=None, gt=0)
    speed_limit_provenance: Literal[
        "OSM_EXPLICIT", "MODELED", "EDUCATIONAL_REFERENCE", "UNKNOWN"
    ] = "UNKNOWN"
    match_quality: Literal["HIGH", "MEDIUM", "LOW", "UNMATCHED"] | None = None
    road_references: tuple[RoadReference, ...] = ()
    place: PlaceReference | None = None
    evidence_limitations: tuple[str, ...] = ()


class GeographicProviderError(FrozenModel):
    request_key: str
    message: str


class GeographicEnrichmentResult(FrozenModel):
    provider_id: str
    provider_version: str
    enrichment_version: str
    osm_pbf_checksum: str
    matched_intervals: tuple[GeographicIntervalMatch, ...]
    events: tuple[GeographicEvent, ...]
    provider_errors: tuple[GeographicProviderError, ...]
    eligible_interval_count: int = Field(ge=0)
    matched_interval_count: int = Field(ge=0)
    explicit_speed_limit_interval_count: int = Field(ge=0)
    place_reference_observation_count: int = Field(ge=0)
    place_observation_count: int = Field(ge=0)
    administrative_boundary_observation_count: int = Field(ge=0, default=0)
    match_coverage: float = Field(ge=0, le=1)
    explicit_speed_limit_coverage: float = Field(ge=0, le=1)
    place_name_coverage: float = Field(ge=0, le=1)
    trace_request_count: int = Field(ge=0)
    trace_cache_hit_count: int = Field(ge=0)


class ValhallaTraceAttributesProvider:
    provider_id = GEOGRAPHIC_PROVIDER_ID
    provider_version = GEOGRAPHIC_PROVIDER_VERSION

    def __init__(
        self,
        endpoint: str,
        *,
        map_checksum: str,
        cache_directory: str | Path,
        timeout_seconds: float = 30,
        max_points_per_request: int = 250,
    ) -> None:
        if not 2 <= max_points_per_request <= 1_000:
            raise ValueError("max_points_per_request must be between 2 and 1000.")
        self.endpoint = endpoint.rstrip("/")
        self.map_checksum = map_checksum
        self.cache_directory = Path(cache_directory)
        self.cache_directory.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds
        self.max_points_per_request = max_points_per_request
        self.request_count = 0
        self.cache_hit_count = 0

    def trace(self, points: Sequence[GPSObservation]) -> Mapping[str, object]:
        if len(points) < 2:
            raise ValueError("A Valhalla trace requires at least two observations.")
        shape = _encode_polyline(
            [(point.latitude, point.longitude) for point in points],
            precision=6,
        )
        request_payload: dict[str, object] = {
            "encoded_polyline": shape,
            "shape_match": "map_snap",
            "costing": "auto",
            "filters": {
                "attributes": [
                    "edge.way_id",
                    "edge.road_class",
                    "edge.names",
                    "edge.speed_limit",
                    "edge.speed",
                    "edge.begin_shape_index",
                    "edge.end_shape_index",
                    "shape",
                    "matched",
                ],
            },
        }
        cache_key = _stable_hash({
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "map_checksum": self.map_checksum,
            "request": request_payload,
        })
        cache_path = self.cache_directory / f"{cache_key}.json"
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("cache_key") == cache_key:
                    response = cached.get("response")
                    if (
                        isinstance(response, dict)
                        and isinstance(response.get("edges"), list)
                        and isinstance(response.get("matched_points"), list)
                    ):
                        self.cache_hit_count += 1
                        return response
            except (OSError, json.JSONDecodeError):
                pass
            cache_path.unlink(missing_ok=True)

        request = Request(
            f"{self.endpoint}/trace_attributes",
            data=json.dumps(
                request_payload,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        self.request_count += 1
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.load(response)
        except HTTPError as error:
            body = error.read(1_000).decode("utf-8", errors="replace")
            raise RuntimeError(f"Valhalla returned HTTP {error.code}: {body}") from error
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Valhalla trace request failed: {error}") from error
        if not isinstance(payload, dict) or not isinstance(payload.get("edges"), list):
            raise RuntimeError("Valhalla trace response must contain an edges array.")
        if not isinstance(payload.get("matched_points"), list):
            raise RuntimeError(
                "Valhalla trace response must contain a matched_points array."
            )
        _atomic_write_json(cache_path, {"cache_key": cache_key, "response": payload})
        return payload


class OSMWayTagLookup:
    """Read the existing Generator-built way tag index without changing it."""

    def __init__(self, index_path: str | Path) -> None:
        self.index_path = Path(index_path)
        if not self.index_path.is_file():
            raise FileNotFoundError(f"OSM way-tag index not found: {self.index_path}")

    def get_many(
        self,
        way_ids: Sequence[int],
        *,
        pbf_path: str | Path | None = None,
        cache_path: str | Path | None = None,
    ) -> dict[int, dict[str, str]]:
        requested = sorted(set(way_ids))
        if not requested:
            return {}
        existing = self._query(self.index_path, requested)
        remaining = set(requested) - set(existing)
        if not remaining or cache_path is None:
            return existing
        cache = Path(cache_path)
        cache.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(cache) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS way_tags "
                "(way_id INTEGER PRIMARY KEY, tags_json TEXT NOT NULL)"
            )
        cached = self._query(cache, sorted(remaining))
        existing.update(cached)
        remaining.difference_update(cached)
        if not remaining or pbf_path is None:
            return existing
        pbf = Path(pbf_path)
        if not pbf.is_file():
            raise FileNotFoundError(f"OSM PBF not found: {pbf}")
        try:
            import osmium
        except ImportError as error:
            raise RuntimeError(
                "Extracting missing OSM way tags requires optional PyOsmium."
            ) from error

        wanted_tags = (
            "highway",
            "maxspeed",
            "maxspeed:hgv",
            "maxspeed:conditional",
            "name",
            "name:ru",
            "name:kk",
            "ref",
            "surface",
            "lanes",
            "oneway",
        )
        with sqlite3.connect(cache) as connection:
            class WayTagCollector(osmium.SimpleHandler):
                def way(self, way: osmium.osm.Way) -> None:
                    if way.id not in remaining:
                        return
                    tags = {
                        key: way.tags[key]
                        for key in wanted_tags
                        if key in way.tags
                    }
                    connection.execute(
                        "INSERT OR REPLACE INTO way_tags(way_id,tags_json) VALUES (?,?)",
                        (
                            way.id,
                            json.dumps(
                                tags,
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                        ),
                    )

            WayTagCollector().apply_file(str(pbf), locations=False)
            connection.commit()
        existing.update(self._query(cache, sorted(remaining)))
        return existing

    @staticmethod
    def _query(path: Path, way_ids: Sequence[int]) -> dict[int, dict[str, str]]:
        if not way_ids or not path.is_file():
            return {}
        placeholders = ",".join("?" for _ in way_ids)
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                f"SELECT way_id,tags_json FROM way_tags WHERE way_id IN ({placeholders})",
                list(way_ids),
            ).fetchall()
        return {
            int(way_id): json.loads(tags_json)
            for way_id, tags_json in rows
        }


class OSMSettlementIndex:
    """Build and reuse an independent proximity index of OSM settlement nodes."""

    PLACE_TYPES = frozenset({"city", "town", "village", "hamlet"})

    def __init__(
        self,
        pbf_path: str | Path,
        index_path: str | Path,
        *,
        pbf_checksum: str,
    ) -> None:
        self.pbf_path = Path(pbf_path)
        self.index_path = Path(index_path)
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.pbf_path.is_file():
            raise FileNotFoundError(f"OSM PBF not found: {self.pbf_path}")
        if not self._is_current(pbf_checksum):
            self._build(pbf_checksum)
        self._settlements = self._load()
        self._geod = Geod(ellps="WGS84")
        self._grid_cell_degrees = 0.25
        grid: dict[tuple[int, int], list[tuple[int, str, str, float, float]]] = defaultdict(list)
        for item in self._settlements:
            grid[self._cell(item[3], item[4])].append(item)
        self._settlement_grid = {
            key: tuple(value) for key, value in grid.items()
        }

    def nearest(
        self,
        latitude: float,
        longitude: float,
        *,
        radius_meters: float = CITY_PROXIMITY_RADIUS_METERS,
    ) -> PlaceReference | None:
        closest: PlaceReference | None = None
        latitude_delta = radius_meters / 110_000 + self._grid_cell_degrees
        cosine = max(0.01, math.cos(math.radians(latitude)))
        longitude_delta = (
            radius_meters / (111_320 * cosine) + self._grid_cell_degrees
        )
        candidates: set[tuple[int, str, str, float, float]] = set()
        lat_min = max(-90, latitude - latitude_delta)
        lat_max = min(90, latitude + latitude_delta)
        lon_min = max(-180, longitude - longitude_delta)
        lon_max = min(180, longitude + longitude_delta)
        for lat_cell in range(
            self._cell(lat_min, 0)[0],
            self._cell(lat_max, 0)[0] + 1,
        ):
            for lon_cell in range(
                self._cell(0, lon_min)[1],
                self._cell(0, lon_max)[1] + 1,
            ):
                candidates.update(self._settlement_grid.get((lat_cell, lon_cell), ()))
        for node_id, name, place_type, lat, lon in candidates:
            _, _, distance = self._geod.inv(longitude, latitude, lon, lat)
            if distance <= radius_meters and (
                closest is None or distance < closest.distance_meters
            ):
                closest = PlaceReference(
                    osm_node_id=node_id,
                    name=name,
                    place_type=place_type,
                    latitude=lat,
                    longitude=lon,
                    distance_meters=max(0.0, distance),
                )
        return closest

    def _cell(self, latitude: float, longitude: float) -> tuple[int, int]:
        return (
            floor((latitude + 90) / self._grid_cell_degrees),
            floor((longitude + 180) / self._grid_cell_degrees),
        )

    def _is_current(self, pbf_checksum: str) -> bool:
        if not self.index_path.is_file():
            return False
        try:
            with sqlite3.connect(f"file:{self.index_path}?mode=ro", uri=True) as conn:
                row = conn.execute(
                    "SELECT value FROM metadata WHERE key='pbf_checksum'"
                ).fetchone()
                version = conn.execute(
                    "SELECT value FROM metadata WHERE key='schema_version'"
                ).fetchone()
            return bool(
                row and row[0] == pbf_checksum and version
                and version[0] == OSM_TAG_SCHEMA_VERSION
            )
        except sqlite3.Error:
            return False

    def _build(self, pbf_checksum: str) -> None:
        try:
            import osmium
        except ImportError as error:
            raise RuntimeError(
                "Geographic enrichment requires the optional PyOsmium dependency."
            ) from error
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.index_path.name}.",
            suffix=".tmp",
            dir=self.index_path.parent,
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with sqlite3.connect(tmp_path) as conn:
                conn.execute("""
                    CREATE TABLE settlements(
                        node_id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        place_type TEXT NOT NULL,
                        latitude REAL NOT NULL,
                        longitude REAL NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)
                """)
                conn.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    (
                        ("pbf_checksum", pbf_checksum),
                        ("schema_version", OSM_TAG_SCHEMA_VERSION),
                    ),
                )

                class SettlementHandler(osmium.SimpleHandler):
                    def node(self, node: osmium.osm.Node) -> None:
                        place_type = node.tags.get("place")
                        name = (
                            node.tags.get("name")
                            or node.tags.get("name:kk")
                            or node.tags.get("name:ru")
                            or node.tags.get("name:en")
                        )
                        if (
                            place_type in OSMSettlementIndex.PLACE_TYPES
                            and name
                            and node.location.valid()
                        ):
                            conn.execute(
                                "INSERT OR REPLACE INTO settlements VALUES (?, ?, ?, ?, ?)",
                                (
                                    node.id,
                                    name,
                                    place_type,
                                    node.location.lat,
                                    node.location.lon,
                                ),
                            )

                SettlementHandler().apply_file(str(self.pbf_path), locations=False)
                conn.execute("CREATE INDEX ix_settlements_type ON settlements(place_type)")
            os.replace(tmp_path, self.index_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def _load(self) -> tuple[tuple[int, str, str, float, float], ...]:
        with sqlite3.connect(f"file:{self.index_path}?mode=ro", uri=True) as conn:
            return tuple(conn.execute(
                "SELECT node_id, name, place_type, latitude, longitude "
                "FROM settlements ORDER BY node_id"
            ).fetchall())


@dataclass(frozen=True)
class _AdministrativeBoundary:
    relation_id: int
    name: str
    place_type: str
    node_id: int
    latitude: float
    longitude: float
    admin_level: int
    min_longitude: float
    min_latitude: float
    max_longitude: float
    max_latitude: float
    polygons: tuple[
        tuple[
            tuple[tuple[float, float], ...],
            tuple[tuple[tuple[float, float], ...], ...],
        ],
        ...,
    ]


class OSMAdministrativeBoundaryIndex:
    """Cache matched settlement administrative polygons from the approved PBF."""

    def __init__(
        self,
        pbf_path: str | Path,
        index_path: str | Path,
        settlements: OSMSettlementIndex,
        *,
        pbf_checksum: str,
    ) -> None:
        self.pbf_path = Path(pbf_path)
        self.index_path = Path(index_path)
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.pbf_path.is_file():
            raise FileNotFoundError(f"OSM PBF not found: {self.pbf_path}")
        if not self._is_current(pbf_checksum):
            self._build(pbf_checksum, settlements._settlements)
        self._boundaries = self._load()
        self._geod = Geod(ellps="WGS84")

    def containing(
        self,
        latitude: float,
        longitude: float,
    ) -> PlaceReference | None:
        candidates = [
            boundary
            for boundary in self._boundaries
            if (
                boundary.min_longitude <= longitude <= boundary.max_longitude
                and boundary.min_latitude <= latitude <= boundary.max_latitude
                and _point_in_boundary(latitude, longitude, boundary.polygons)
            )
        ]
        if not candidates:
            return None
        boundary = max(
            candidates,
            key=lambda item: (
                item.admin_level,
                _place_type_priority(item.place_type),
                item.name,
            ),
        )
        _, _, distance = self._geod.inv(
            longitude,
            latitude,
            boundary.longitude,
            boundary.latitude,
        )
        return PlaceReference(
            osm_node_id=boundary.node_id,
            osm_relation_id=boundary.relation_id,
            evidence_type="OSM_ADMIN_BOUNDARY",
            name=boundary.name,
            place_type=boundary.place_type,
            latitude=boundary.latitude,
            longitude=boundary.longitude,
            distance_meters=max(0.0, distance),
        )

    def _is_current(self, pbf_checksum: str) -> bool:
        if not self.index_path.is_file():
            return False
        try:
            with sqlite3.connect(f"file:{self.index_path}?mode=ro", uri=True) as conn:
                values = dict(conn.execute(
                    "SELECT key,value FROM metadata"
                ).fetchall())
            return (
                values.get("pbf_checksum") == pbf_checksum
                and values.get("schema_version") == OSM_BOUNDARY_SCHEMA_VERSION
            )
        except sqlite3.Error:
            return False

    def _build(
        self,
        pbf_checksum: str,
        settlements: Sequence[tuple[int, str, str, float, float]],
    ) -> None:
        try:
            import osmium
        except ImportError as error:
            raise RuntimeError(
                "Building OSM administrative boundaries requires PyOsmium."
            ) from error

        by_name: dict[str, list[tuple[int, str, float, float]]] = defaultdict(list)
        for node_id, name, place_type, latitude, longitude in settlements:
            by_name[_normalize_place_name(name)].append(
                (node_id, place_type, latitude, longitude)
            )
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.index_path.name}.",
            suffix=".tmp",
            dir=self.index_path.parent,
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with sqlite3.connect(tmp_path) as connection:
                connection.execute("""
                    CREATE TABLE boundaries(
                        relation_id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        place_type TEXT NOT NULL,
                        node_id INTEGER NOT NULL,
                        latitude REAL NOT NULL,
                        longitude REAL NOT NULL,
                        admin_level INTEGER NOT NULL,
                        min_longitude REAL NOT NULL,
                        min_latitude REAL NOT NULL,
                        max_longitude REAL NOT NULL,
                        max_latitude REAL NOT NULL,
                        polygons_json TEXT NOT NULL
                    )
                """)
                connection.execute("""
                    CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)
                """)
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?)",
                    (
                        ("pbf_checksum", pbf_checksum),
                        ("schema_version", OSM_BOUNDARY_SCHEMA_VERSION),
                    ),
                )

                class BoundaryHandler(osmium.SimpleHandler):
                    def area(self, area: osmium.osm.Area) -> None:
                        tags = area.tags
                        if (
                            area.from_way()
                            or tags.get("boundary") != "administrative"
                        ):
                            return
                        try:
                            admin_level = int(tags.get("admin_level", ""))
                        except ValueError:
                            return
                        if not 4 <= admin_level <= 10:
                            return

                        candidate_names = tuple(
                            tags.get(key)
                            for key in (
                                "name",
                                "name:kk",
                                "name:ru",
                                "name:en",
                                "official_name",
                                "alt_name",
                            )
                            if tags.get(key)
                        )
                        match = next(
                            (
                                place
                                for candidate in candidate_names
                                for place in by_name.get(
                                    _normalize_place_name(candidate), ()
                                )
                            ),
                            None,
                        )
                        if match is None:
                            return
                        node_id, place_type, place_latitude, place_longitude = match
                        name = (
                            tags.get("name")
                            or tags.get("name:kk")
                            or tags.get("name:ru")
                            or tags.get("name:en")
                            or candidate_names[0]
                        )
                        polygons = []
                        for outer in area.outer_rings():
                            outer_points = _ring_coordinates(outer)
                            if len(outer_points) < 4:
                                continue
                            holes = tuple(
                                points
                                for inner in area.inner_rings(outer)
                                if len(points := _ring_coordinates(inner)) >= 4
                            )
                            polygons.append((outer_points, holes))
                        if not polygons:
                            return
                        all_points = [
                            point
                            for outer, _ in polygons
                            for point in outer
                        ]
                        relation_id = int(area.orig_id())
                        connection.execute(
                            "INSERT OR REPLACE INTO boundaries VALUES "
                            "(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                relation_id,
                                name,
                                place_type,
                                node_id,
                                place_latitude,
                                place_longitude,
                                admin_level,
                                min(point[0] for point in all_points),
                                min(point[1] for point in all_points),
                                max(point[0] for point in all_points),
                                max(point[1] for point in all_points),
                                json.dumps(
                                    polygons,
                                    separators=(",", ":"),
                                    allow_nan=False,
                                ),
                            ),
                        )

                BoundaryHandler().apply_file(str(self.pbf_path), locations=True)
                connection.commit()
            os.replace(tmp_path, self.index_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def _load(self) -> tuple[_AdministrativeBoundary, ...]:
        with sqlite3.connect(f"file:{self.index_path}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT relation_id,name,place_type,node_id,latitude,longitude,"
                "admin_level,min_longitude,min_latitude,max_longitude,max_latitude,"
                "polygons_json FROM boundaries ORDER BY relation_id"
            ).fetchall()
        return tuple(
            _AdministrativeBoundary(
                relation_id=row[0],
                name=row[1],
                place_type=row[2],
                node_id=row[3],
                latitude=row[4],
                longitude=row[5],
                admin_level=row[6],
                min_longitude=row[7],
                min_latitude=row[8],
                max_longitude=row[9],
                max_latitude=row[10],
                polygons=tuple(
                    (
                        tuple(tuple(point) for point in outer),
                        tuple(
                            tuple(tuple(point) for point in hole)
                            for hole in holes
                        ),
                    )
                    for outer, holes in json.loads(row[11])
                ),
            )
            for row in rows
        )


class EmptySettlementIndex:
    def nearest(
        self,
        latitude: float,
        longitude: float,
        *,
        radius_meters: float = CITY_PROXIMITY_RADIUS_METERS,
    ) -> None:
        return None


def _lookup_place(
    latitude: float,
    longitude: float,
    settlements: OSMSettlementIndex,
    administrative_boundaries: OSMAdministrativeBoundaryIndex | None,
    radius_meters: float,
) -> PlaceReference | None:
    if administrative_boundaries is not None:
        place = administrative_boundaries.containing(latitude, longitude)
        if place is not None:
            return place
    return settlements.nearest(
        latitude,
        longitude,
        radius_meters=radius_meters,
    )


def enrich_geography(
    result: AnalysisResult,
    observations: Sequence[GPSObservation],
    provider: GeographicEnrichmentProvider,
    osm_way_index: OSMWayTagLookup,
    settlements: OSMSettlementIndex,
    *,
    osm_pbf_checksum: str,
    administrative_boundaries: OSMAdministrativeBoundaryIndex | None = None,
    pbf_path: str | Path | None = None,
    way_tag_cache_path: str | Path | None = None,
    settlement_error: str | None = None,
    administrative_boundary_error: str | None = None,
    speed_tolerance_kmh: float = 5,
    minimum_consecutive_speeding_intervals: int = 2,
    city_proximity_radius_meters: float = CITY_PROXIMITY_RADIUS_METERS,
) -> GeographicEnrichmentResult:
    if speed_tolerance_kmh < 0:
        raise ValueError("speed_tolerance_kmh must be non-negative.")
    if minimum_consecutive_speeding_intervals < 2:
        raise ValueError("At least two consecutive intervals are required.")

    observations_by_index: dict[int, GPSObservation] = {}
    for index, value in enumerate(observations):
        observation = (
            value if isinstance(value, GPSObservation)
            else GPSObservation.model_validate(value)
        )
        observations_by_index[index] = observation

    requests_before = getattr(provider, "request_count", 0)
    cache_hits_before = getattr(provider, "cache_hit_count", 0)
    runs = _reliable_runs(result.intervals, observations_by_index)
    interval_by_pair = {
        (interval.start_observation_index, interval.end_observation_index): interval
        for interval in result.intervals
    }
    matches: dict[str, GeographicIntervalMatch] = {}
    errors: list[GeographicProviderError] = []
    successful_traces: list[
        tuple[list[tuple[int, GPSObservation]], Mapping[str, object]]
    ] = []
    all_way_ids: set[int] = set()
    for run in runs:
        for batch in _bounded_trace_batches(
            run,
            max_points=provider.max_points_per_request,
            max_distance_meters=MAX_TRACE_DISTANCE_METERS,
        ):
            key = _stable_hash([
                _observation_cache_value(item[1]) for item in batch
            ])
            segment_distance = _trace_distance(batch)
            if segment_distance > MAX_TRACE_DISTANCE_METERS:
                errors.append(GeographicProviderError(
                    request_key=key,
                    message=(
                        f"Single reliable observation interval spans "
                        f"{segment_distance:.1f} m, above the bounded trace limit."
                    ),
                ))
                continue
            try:
                response = provider.trace([item[1] for item in batch])
                edges = response.get("edges")
                matched_points = response.get("matched_points")
                if not isinstance(edges, list) or not isinstance(matched_points, list):
                    raise ValueError(
                        "Valhalla trace response must contain edges and matched_points arrays."
                    )
                all_way_ids.update(
                    edge["way_id"]
                    for edge in edges
                    if isinstance(edge, dict) and isinstance(edge.get("way_id"), int)
                )
                successful_traces.append((batch, response))
            except (RuntimeError, ValueError, KeyError, TypeError) as error:
                errors.append(GeographicProviderError(
                    request_key=key,
                    message=str(error)[:1_000],
                ))

    try:
        tags_by_way = osm_way_index.get_many(
            sorted(all_way_ids),
            pbf_path=pbf_path,
            cache_path=way_tag_cache_path,
        )
    except (OSError, RuntimeError, sqlite3.Error) as error:
        errors.append(GeographicProviderError(
            request_key=_stable_hash(sorted(all_way_ids)),
            message=f"OSM road-tag lookup failed: {error}"[:1_000],
        ))
        tags_by_way = {}
    if settlement_error:
        errors.append(GeographicProviderError(
            request_key=_stable_hash({
                "provider": "osm-settlement-index",
                "pbf_checksum": osm_pbf_checksum,
            }),
            message=f"OSM settlement lookup unavailable: {settlement_error}"[:1_000],
        ))
    if administrative_boundary_error:
        errors.append(GeographicProviderError(
            request_key=_stable_hash({
                "provider": "osm-administrative-boundaries",
                "pbf_checksum": osm_pbf_checksum,
            }),
            message=(
                "OSM administrative boundary lookup unavailable: "
                f"{administrative_boundary_error}"
            )[:1_000],
        ))
    for batch, response in successful_traces:
        key = _stable_hash([_observation_cache_value(item[1]) for item in batch])
        try:
            _map_trace_batch(
                batch,
                response,
                interval_by_pair,
                tags_by_way,
                matches,
            )
        except (ValueError, KeyError, TypeError) as error:
            errors.append(GeographicProviderError(
                request_key=key,
                message=f"Valhalla response mapping failed: {error}"[:1_000],
            ))

    ordered_matches = tuple(
        matches[key] for key in sorted(matches)
    )
    events = _detect_possible_speeding(
        result.intervals,
        matches,
        speed_tolerance_kmh=speed_tolerance_kmh,
        minimum_consecutive_intervals=minimum_consecutive_speeding_intervals,
        provider_id=provider.provider_id,
        provider_version=provider.provider_version,
        osm_pbf_checksum=osm_pbf_checksum,
    )
    place_by_index: dict[int, PlaceReference] = {}
    for index, observation in observations_by_index.items():
        place = _lookup_place(
            observation.latitude,
            observation.longitude,
            settlements,
            administrative_boundaries,
            city_proximity_radius_meters,
        )
        if place is not None:
            place_by_index[index] = place

    stop_events = [event for event in result.events if event.event_type == "STOP"]
    for event in stop_events:
        if event.start_latitude is None or event.start_longitude is None:
            continue
        place = _lookup_place(
            event.start_latitude,
            event.start_longitude,
            settlements,
            administrative_boundaries,
            city_proximity_radius_meters,
        )
        if place is None:
            continue
        source_id = event.event_id
        city_event_type = (
            "CITY_VISIT"
            if place.evidence_type == "OSM_ADMIN_BOUNDARY"
            else "CITY_PROXIMITY"
        )
        place_source_id = place.osm_relation_id or place.osm_node_id
        events.append(GeographicEvent(
            event_id=uuid5(
                NAMESPACE_URL,
                f"gps-track-rag.city-location.v2/"
                f"{event.event_id}/{city_event_type}/{place_source_id}",
            ),
            event_type=city_event_type,
            driver_id=event.driver_id,
            geographic_provider_id=provider.provider_id,
            geographic_provider_version=provider.provider_version,
            geographic_enrichment_version=GEOGRAPHIC_ENRICHMENT_VERSION,
            osm_pbf_checksum=osm_pbf_checksum,
            started_at=event.started_at,
            ended_at=event.ended_at,
            source_event_ids=(source_id,),
            place=place,
            evidence_limitations=(
                (
                    "OSM administrative-boundary membership is inferred from "
                    "GPS coordinates and their location accuracy."
                    if city_event_type == "CITY_VISIT"
                    else "Proximity to an OSM settlement node; not proof of entering a boundary."
                ),
                "A GPS stop is not evidence of verified rest or intent.",
            ),
        ))

    eligible = sum(
        interval.usable_for_statistics
        and "PROBABLE_GPS_OUTLIER" not in interval.quality_flags
        and "OBSERVATION_GAP" not in interval.quality_flags
        for interval in result.intervals
    )
    matched_count = sum(item.matched for item in ordered_matches)
    explicit_count = sum(
        item.explicit_speed_limit_kmh is not None
        and item.speed_limit_provenance == "OSM_EXPLICIT"
        for item in ordered_matches
    )
    total_observations = len(observations_by_index)
    return GeographicEnrichmentResult(
        provider_id=provider.provider_id,
        provider_version=provider.provider_version,
        enrichment_version=GEOGRAPHIC_ENRICHMENT_VERSION,
        osm_pbf_checksum=osm_pbf_checksum,
        matched_intervals=ordered_matches,
        events=tuple(sorted(events, key=lambda event: (
            str(event.driver_id), event.started_at, event.event_type, str(event.event_id)
        ))),
        provider_errors=tuple(errors),
        eligible_interval_count=eligible,
        matched_interval_count=matched_count,
        explicit_speed_limit_interval_count=explicit_count,
        place_reference_observation_count=total_observations,
        place_observation_count=len(place_by_index),
        administrative_boundary_observation_count=sum(
            place.evidence_type == "OSM_ADMIN_BOUNDARY"
            for place in place_by_index.values()
        ),
        match_coverage=matched_count / eligible if eligible else 0,
        explicit_speed_limit_coverage=explicit_count / matched_count if matched_count else 0,
        place_name_coverage=(
            len(place_by_index) / total_observations if total_observations else 0
        ),
        trace_request_count=getattr(provider, "request_count", 0) - requests_before,
        trace_cache_hit_count=(
            getattr(provider, "cache_hit_count", 0) - cache_hits_before
        ),
    )


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reliable_runs(
    intervals: Sequence[ObservationInterval],
    observations_by_index: Mapping[int, GPSObservation],
) -> list[list[tuple[int, GPSObservation]]]:
    runs: list[list[tuple[int, GPSObservation]]] = []
    current: list[tuple[int, GPSObservation]] = []
    ordered = sorted(intervals, key=lambda item: (
        str(item.driver_id), item.started_at, item.ended_at
    ))
    for interval in ordered:
        reliable = (
            interval.usable_for_statistics
            and "PROBABLE_GPS_OUTLIER" not in interval.quality_flags
            and "OBSERVATION_GAP" not in interval.quality_flags
        )
        start = observations_by_index.get(interval.start_observation_index)
        end = observations_by_index.get(interval.end_observation_index)
        if not reliable or start is None or end is None:
            if len(current) >= 2:
                runs.append(current)
            current = []
            continue
        if current and (
            current[-1][1].driver_id != start.driver_id
            or current[-1][1].recorded_at != start.recorded_at
        ):
            if len(current) >= 2:
                runs.append(current)
            current = []
        if not current:
            current = [(interval.start_observation_index, start)]
        if current[-1][0] != interval.end_observation_index:
            current.append((interval.end_observation_index, end))
    if len(current) >= 2:
        runs.append(current)
    return runs


def _bounded_trace_batches(
    run: Sequence[tuple[int, GPSObservation]],
    *,
    max_points: int,
    max_distance_meters: float,
) -> list[list[tuple[int, GPSObservation]]]:
    batches: list[list[tuple[int, GPSObservation]]] = []
    start = 0
    while start < len(run) - 1:
        end = start + 1
        distance = _point_distance(run[start][1], run[end][1])
        while end + 1 < len(run) and end - start + 2 <= max_points:
            next_distance = _point_distance(run[end][1], run[end + 1][1])
            if distance + next_distance > max_distance_meters:
                break
            distance += next_distance
            end += 1
        batches.append(list(run[start:end + 1]))
        start = end
    return batches


def _trace_distance(batch: Sequence[tuple[int, GPSObservation]]) -> float:
    return sum(
        _point_distance(left[1], right[1])
        for left, right in zip(batch, batch[1:])
    )


def _point_distance(start: GPSObservation, end: GPSObservation) -> float:
    _, _, distance = _GEOD.inv(
        start.longitude,
        start.latitude,
        end.longitude,
        end.latitude,
    )
    return max(0.0, distance)


def _normalize_place_name(value: str) -> str:
    return " ".join(value.casefold().split())


def _place_type_priority(place_type: str) -> int:
    return {"city": 4, "town": 3, "village": 2, "hamlet": 1}.get(place_type, 0)


def _ring_coordinates(ring: object) -> tuple[tuple[float, float], ...]:
    coordinates = []
    for node in ring:
        if node.location.valid():
            coordinates.append((float(node.lon), float(node.lat)))
    return tuple(coordinates)


def _point_in_boundary(
    latitude: float,
    longitude: float,
    polygons: Sequence[
        tuple[
            Sequence[tuple[float, float]],
            Sequence[Sequence[tuple[float, float]]],
        ]
    ],
) -> bool:
    return any(
        _point_in_ring(longitude, latitude, outer)
        and not any(
            _point_in_ring(longitude, latitude, hole)
            for hole in holes
        )
        for outer, holes in polygons
    )


def _point_in_ring(
    longitude: float,
    latitude: float,
    ring: Sequence[tuple[float, float]],
) -> bool:
    if len(ring) < 3:
        return False
    inside = False
    previous_longitude, previous_latitude = ring[-1]
    for current_longitude, current_latitude in ring:
        cross = (
            (longitude - previous_longitude)
            * (current_latitude - previous_latitude)
            - (latitude - previous_latitude)
            * (current_longitude - previous_longitude)
        )
        if (
            abs(cross) <= 1e-12
            and min(previous_longitude, current_longitude) - 1e-12
            <= longitude
            <= max(previous_longitude, current_longitude) + 1e-12
            and min(previous_latitude, current_latitude) - 1e-12
            <= latitude
            <= max(previous_latitude, current_latitude) + 1e-12
        ):
            return True
        crosses_latitude = (current_latitude > latitude) != (
            previous_latitude > latitude
        )
        if crosses_latitude:
            crossing_longitude = (
                (previous_longitude - current_longitude)
                * (latitude - current_latitude)
                / (previous_latitude - current_latitude)
                + current_longitude
            )
            if longitude < crossing_longitude:
                inside = not inside
        previous_longitude, previous_latitude = (
            current_longitude,
            current_latitude,
        )
    return inside


def _map_trace_batch(
    batch: Sequence[tuple[int, GPSObservation]],
    response: Mapping[str, object],
    interval_by_pair: Mapping[tuple[int, int], ObservationInterval],
    tags_by_way: Mapping[int, Mapping[str, str]],
    output: dict[str, GeographicIntervalMatch],
) -> None:
    edges = response.get("edges")
    points = response.get("matched_points")
    if not isinstance(edges, list) or not isinstance(points, list):
        raise ValueError("Valhalla trace must contain edges and matched_points arrays.")
    confidence_value = response.get("confidence_score")
    confidence = (
        float(confidence_value)
        if isinstance(confidence_value, (int, float))
        and math.isfinite(float(confidence_value))
        else None
    )
    roads = [_road_reference(edge, tags_by_way) for edge in edges]

    for local_index in range(min(len(batch) - 1, len(points) - 1)):
        from_point, to_point = points[local_index], points[local_index + 1]
        if not isinstance(from_point, dict) or not isinstance(to_point, dict):
            continue
        if (
            from_point.get("type") != "matched"
            or to_point.get("type") != "matched"
        ):
            continue
        from_edge = from_point.get("edge_index")
        to_edge = to_point.get("edge_index")
        snapped_distances = [
            point.get("distance_from_trace_point")
            for point in (from_point, to_point)
            if isinstance(point.get("distance_from_trace_point"), (int, float))
        ]
        if (
            not isinstance(from_edge, int)
            or not isinstance(to_edge, int)
            or not (0 <= from_edge < len(roads))
            or not (0 <= to_edge < len(roads))
        ):
            continue
        interval = interval_by_pair.get(
            (batch[local_index][0], batch[local_index + 1][0])
        )
        if interval is None:
            continue
        lo, hi = sorted((from_edge, to_edge))
        interval_roads = tuple(
            road for road in roads[lo:hi + 1]
            if isinstance(road, RoadReference)
        )
        snap_distance = max(snapped_distances) if snapped_distances else None
        reliable_match = (
            confidence is not None
            and confidence >= MIN_MATCH_CONFIDENCE
            and snap_distance is not None
            and snap_distance <= MATCH_DISTANCE_LIMIT_METERS
            and bool(interval_roads)
        )
        explicit_limits = [
            road.explicit_speed_limit_kmh for road in interval_roads
            if road.speed_limit_source == "OSM_EXPLICIT"
            and road.explicit_speed_limit_kmh is not None
        ]
        all_explicit = bool(interval_roads) and (
            len(explicit_limits) == len(interval_roads)
        )
        speeds = [road.modeled_speed_kmh for road in interval_roads if road.modeled_speed_kmh]
        interval_id = _interval_id(interval)
        output[interval_id] = GeographicIntervalMatch(
            interval_id=interval_id,
            driver_id=interval.driver_id,
            started_at=interval.started_at,
            ended_at=interval.ended_at,
            matched=reliable_match,
            match_quality=(
                "HIGH" if reliable_match and confidence is not None and confidence >= 0.8
                else "MEDIUM" if reliable_match
                else "LOW" if interval_roads
                else "UNMATCHED"
            ),
            confidence_score=confidence,
            max_snap_distance_meters=snap_distance,
            roads=interval_roads,
            explicit_speed_limit_kmh=max(explicit_limits) if all_explicit else None,
            speed_limit_provenance="OSM_EXPLICIT" if all_explicit else "UNKNOWN",
            modeled_speed_kmh=(sum(speeds) / len(speeds)) if speeds else None,
        )


def _road_reference(
    edge: object,
    tags_by_way: Mapping[int, Mapping[str, str]],
) -> RoadReference | None:
    if not isinstance(edge, dict):
        return None
    way_id = edge.get("way_id")
    if not isinstance(way_id, int):
        return None
    tags = tags_by_way.get(way_id, {})
    names = edge.get("names")
    if isinstance(names, list):
        name = ", ".join(str(item) for item in names if item)
    elif isinstance(names, str):
        name = names
    else:
        name = None
    name = name or tags.get("name") or tags.get("name:ru") or tags.get("name:kk")
    maxspeed = tags.get("maxspeed:hgv") or tags.get("maxspeed")
    speed_limit = _parse_maxspeed(maxspeed)
    valhalla_limit = _positive_number(edge.get("speed_limit"))
    modeled_speed = _positive_number(edge.get("speed"))
    return RoadReference(
        way_id=way_id,
        name=name,
        road_class=edge.get("road_class") if isinstance(edge.get("road_class"), str) else None,
        osm_highway=tags.get("highway"),
        explicit_speed_limit_kmh=speed_limit,
        speed_limit_source="OSM_EXPLICIT" if speed_limit is not None else "UNKNOWN",
        raw_maxspeed=maxspeed,
        modeled_speed_kmh=modeled_speed,
        valhalla_speed_limit_kmh=valhalla_limit,
    )


def _detect_possible_speeding(
    intervals: Sequence[ObservationInterval],
    matches: Mapping[str, GeographicIntervalMatch],
    *,
    speed_tolerance_kmh: float,
    minimum_consecutive_intervals: int,
    provider_id: str,
    provider_version: str,
    osm_pbf_checksum: str,
) -> list[GeographicEvent]:
    by_driver: dict[UUID, list[ObservationInterval]] = defaultdict(list)
    for interval in intervals:
        if (
            interval.usable_for_statistics
            and "UNRELIABLE_DISPLACEMENT" not in interval.quality_flags
        ):
            by_driver[interval.driver_id].append(interval)
    events: list[GeographicEvent] = []
    for driver_id, driver_intervals in by_driver.items():
        driver_intervals.sort(key=lambda item: item.started_at)
        run: list[tuple[ObservationInterval, GeographicIntervalMatch]] = []

        def finish_run() -> None:
            if len(run) < minimum_consecutive_intervals:
                run.clear()
                return
            all_roads = tuple(dict.fromkeys(
                road
                for _, match in run
                for road in match.roads
            ))
            speed_limit_pair = max(
                (
                    (interval.estimated_speed_kmh, match.explicit_speed_limit_kmh)
                    for interval, match in run
                    if interval.estimated_speed_kmh is not None
                    and match.explicit_speed_limit_kmh is not None
                ),
                key=lambda pair: (pair[0] - pair[1], pair[0]),
            )
            first, last = run[0][0], run[-1][0]
            source_ids = tuple(_interval_id(interval) for interval, _ in run)
            event_id = uuid5(
                NAMESPACE_URL,
                "gps-track-rag.possible-speeding.v1/"
                + str(driver_id) + "/" + "/".join(source_ids),
            )
            events.append(GeographicEvent(
                event_id=event_id,
                event_type="POSSIBLE_SPEEDING",
                driver_id=driver_id,
                geographic_provider_id=provider_id,
                geographic_provider_version=provider_version,
                geographic_enrichment_version=GEOGRAPHIC_ENRICHMENT_VERSION,
                osm_pbf_checksum=osm_pbf_checksum,
                started_at=first.started_at,
                ended_at=last.ended_at,
                source_interval_ids=source_ids,
                estimated_speed_kmh=speed_limit_pair[0],
                reference_speed_limit_kmh=speed_limit_pair[1],
                speed_limit_provenance="OSM_EXPLICIT",
                match_quality=(
                    "HIGH"
                    if all(match.match_quality == "HIGH" for _, match in run)
                    else "MEDIUM"
                ),
                road_references=all_roads,
                evidence_limitations=(
                    "Displacement speed is an estimate, not certified vehicle speed.",
                    "This is a possible-speeding signal, not a verified legal violation.",
                    "The reference limit comes from explicit OSM maxspeed tags.",
                    "The reported speed and limit are paired from one source interval.",
                ),
            ))
            run.clear()

        for interval in driver_intervals:
            match = matches.get(_interval_id(interval))
            has_explicit_limit = (
                match is not None
                and match.matched
                and match.speed_limit_provenance == "OSM_EXPLICIT"
                and match.explicit_speed_limit_kmh is not None
            )
            over_limit = (
                has_explicit_limit
                and interval.estimated_speed_kmh is not None
                and interval.estimated_speed_kmh
                > match.explicit_speed_limit_kmh + speed_tolerance_kmh
            )
            contiguous = (
                not run or run[-1][0].ended_at == interval.started_at
            )
            if over_limit and contiguous:
                run.append((interval, match))
            else:
                finish_run()
                if over_limit:
                    run.append((interval, match))
        finish_run()
    return events


def _interval_id(interval: ObservationInterval) -> str:
    return (
        f"{interval.driver_id}/{interval.started_at.isoformat()}/"
        f"{interval.ended_at.isoformat()}"
    )


def _observation_cache_value(observation: GPSObservation) -> dict[str, object]:
    return {
        "driver_id": str(observation.driver_id),
        "recorded_at": observation.recorded_at.isoformat(),
        "latitude": observation.latitude,
        "longitude": observation.longitude,
    }


def _parse_maxspeed(value: str | None) -> float | None:
    if not value:
        return None
    normalized = value.strip().lower().replace(",", ".")
    try:
        number = float(normalized.split()[0])
    except (ValueError, IndexError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    if "mph" in normalized:
        number *= 1.609344
    return number


def _positive_number(value: object) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _encode_polyline(
    points: Sequence[tuple[float, float]],
    *,
    precision: int,
) -> str:
    output: list[str] = []
    previous_latitude = previous_longitude = 0
    scale = 10 ** precision
    for latitude, longitude in points:
        for index, coordinate in enumerate((latitude, longitude)):
            current = round(coordinate * scale)
            previous = previous_latitude if index == 0 else previous_longitude
            delta = current - previous
            if index == 0:
                previous_latitude = current
            else:
                previous_longitude = current
            encoded = ~(delta << 1) if delta < 0 else delta << 1
            while encoded >= 0x20:
                output.append(chr((0x20 | (encoded & 0x1F)) + 63))
                encoded >>= 5
            output.append(chr(encoded + 63))
    return "".join(output)


def _stable_hash(payload: object) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _atomic_write_json(path: Path, payload: object) -> None:
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, allow_nan=False)
            handle.write("\n")
        os.replace(temporary_name, path)
    except Exception:
        Path(temporary_name).unlink(missing_ok=True)
        raise
