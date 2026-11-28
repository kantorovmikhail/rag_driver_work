from datetime import datetime
from enum import Enum
from typing import Iterator, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GPSObservation(FrozenModel):
    driver_id: UUID
    recorded_at: datetime
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class GroundTruthEvent(FrozenModel):
    id: UUID
    generation_run_id: UUID
    dataset_revision: int = Field(default=1, ge=1)
    driver_id: UUID
    event_type: Literal[
        "TRIP_START",
        "TRIP_END",
        "DRIVING",
        "BREAK",
        "DAILY_REST",
        "WEEKLY_REST",
        "SHORT_STOP",
        "SPEEDING",
        "GPS_FAILURE",
        "CITY_ENTRY",
        "CITY_EXIT",
    ]
    started_at: datetime
    ended_at: datetime | None = None
    attributes: dict[str, object] = Field(default_factory=dict)


class SimulationStatistics(FrozenModel):
    driver_id: UUID
    route_distance_meters: float = Field(ge=0)
    elapsed_seconds: float = Field(ge=0)
    total_driving_seconds: float = Field(ge=0)
    total_break_seconds: float = Field(default=0, ge=0)
    total_daily_rest_seconds: float = Field(default=0, ge=0)
    total_weekly_rest_seconds: float = Field(default=0, ge=0)
    total_short_stop_seconds: float = Field(default=0, ge=0)
    average_driving_speed_kmh: float | None = None
    maximum_true_speed_kmh: float = 0
    gps_observation_count: int = Field(default=0, ge=0)
    suppressed_gps_observation_count: int = Field(default=0, ge=0)
    gps_failure_count: int = Field(default=0, ge=0)
    gps_failure_seconds: float = Field(default=0, ge=0)
    speeding_event_count: int = Field(default=0, ge=0)
    speeding_seconds: float = Field(default=0, ge=0)
    maximum_speed_excess_kmh: float = Field(default=0, ge=0)
    extended_driving_day_count: int = Field(default=0, ge=0)
    driving_seconds_per_calendar_week: dict[str, float] = Field(default_factory=dict)
    compliance_violation_count: int = Field(default=0, ge=0)


class ValidationIssue(FrozenModel):
    code: str
    message: str
    severity: Literal["ERROR", "WARNING"]
    driver_id: UUID | None = None
    violated_rule: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    actual_duration_seconds: float | None = None
    allowed_duration_seconds: float | None = None


class ValidationResult(FrozenModel):
    valid: bool
    issues: tuple[ValidationIssue, ...] = ()


class DriverSimulationResult(FrozenModel):
    driver_id: UUID
    profile: str
    start_at: datetime
    end_at: datetime
    completed: bool
    observations: tuple[GPSObservation, ...]
    ground_truth_events: tuple[GroundTruthEvent, ...]
    statistics: SimulationStatistics
    validation: ValidationResult


class ObservationBatch(FrozenModel):
    driver_id: UUID
    observations: tuple[GPSObservation, ...]


class SimulationResult(FrozenModel):
    simulation_version: str
    route_snapshot_checksum: str
    configuration_reference: dict[str, object]
    seed: int
    start_at: datetime
    end_at: datetime
    completion_status: Literal["COMPLETED", "PARTIAL", "FAILED"]
    drivers: tuple[DriverSimulationResult, ...]
    aggregate_statistics: dict[str, object]
    validation: ValidationResult

    def iter_observations(self) -> Iterator[GPSObservation]:
        for driver in self.drivers:
            yield from driver.observations

    def iter_ground_truth(self) -> Iterator[GroundTruthEvent]:
        for driver in self.drivers:
            yield from driver.ground_truth_events
