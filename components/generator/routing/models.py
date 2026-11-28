from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Waypoint(FrozenModel):
    name: str = Field(min_length=1)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    waypoint_id: str | None = None


class TruckRoutingConfig(FrozenModel):
    gross_vehicle_weight_tonnes: float = Field(default=40.0, gt=0)
    height_meters: float = Field(default=4.0, gt=0)
    width_meters: float = Field(default=2.55, gt=0)
    length_meters: float = Field(default=18.75, gt=0)
    axle_load_tonnes: float | None = Field(default=11.5, gt=0)


class AttributeSource(str, Enum):
    PROVIDER = "PROVIDER"
    OSM_TAG = "OSM_TAG"
    DERIVED = "DERIVED"
    SIMULATION_DEFAULT = "SIMULATION_DEFAULT"
    UNKNOWN = "UNKNOWN"


class RoadClassification(str, Enum):
    MOTORWAY = "MOTORWAY"
    DIVIDED_ROAD = "DIVIDED_ROAD"
    OTHER_ROAD = "OTHER_ROAD"
    URBAN = "URBAN"
    UNKNOWN = "UNKNOWN"


class AttributeProvenance(FrozenModel):
    source: AttributeSource
    confidence: float = Field(default=1.0, ge=0, le=1)
    explanation: str


class RoadAttribute(FrozenModel):
    name: str
    value: Any
    provenance: AttributeProvenance


class RouteGeometryPoint(FrozenModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RoutingProviderMetadata(FrozenModel):
    name: str
    version: str
    map_dataset_identity: str
    map_dataset_checksum: str
    normalized_response_version: str = "2"


class RouteLeg(FrozenModel):
    leg_id: str
    start_waypoint_index: int = Field(ge=0)
    end_waypoint_index: int = Field(ge=0)
    geometry_index_start: int = Field(ge=0)
    geometry_index_end: int = Field(ge=0)
    start_distance_meters: float = Field(ge=0)
    end_distance_meters: float = Field(ge=0)


class RoadSegment(FrozenModel):
    segment_id: str
    start_distance_meters: float = Field(ge=0)
    end_distance_meters: float = Field(ge=0)
    geometry_index_start: int = Field(ge=0)
    geometry_index_end: int = Field(ge=0)
    length_meters: float = Field(ge=0)
    original_provider_class: str | None = None
    normalized_class: RoadClassification
    attributes: dict[str, RoadAttribute] = Field(default_factory=dict)


class RouteValidationIssue(FrozenModel):
    code: str
    message: str
    severity: str


class RouteValidationResult(FrozenModel):
    valid: bool
    issues: tuple[RouteValidationIssue, ...] = ()


class RouteSnapshot(FrozenModel):
    snapshot_schema_version: str = "1.1"
    snapshot_id: UUID
    route_name: str
    waypoints: tuple[Waypoint, ...]
    truck_config: TruckRoutingConfig
    provider: RoutingProviderMetadata
    geometry: tuple[RouteGeometryPoint, ...]
    legs: tuple[RouteLeg, ...]
    road_segments: tuple[RoadSegment, ...]
    cumulative_distances_meters: tuple[float, ...]
    total_distance_meters: float = Field(ge=0)
    provider_estimated_duration_seconds: float | None = Field(default=None, ge=0)
    created_at: datetime
    validation: RouteValidationResult
    content_checksum: str = ""
