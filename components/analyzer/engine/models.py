from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .configuration import AnalysisConfig


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


SHA256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class GPSObservation(FrozenModel):
    driver_id: UUID
    recorded_at: datetime
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)

    @field_validator("recorded_at")
    @classmethod
    def require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("recorded_at must include a timezone")
        return value.astimezone(timezone.utc)


class AnalysisContext(FrozenModel):
    test_environment_id: UUID | None = None
    dataset_revision: int | None = Field(default=None, ge=1)


class EvidenceQuality(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNKNOWN = "UNKNOWN"


class ActivityClassification(StrEnum):
    MOVEMENT = "MOVEMENT"
    STOP = "STOP"
    OBSERVATION_GAP = "OBSERVATION_GAP"
    UNKNOWN = "UNKNOWN"


class ObservationReference(FrozenModel):
    observation_index: int = Field(ge=0)
    recorded_at: datetime


class EvidenceReference(FrozenModel):
    observation_count: int = Field(ge=1)
    first_observation: ObservationReference
    last_observation: ObservationReference
    rule: str
    limitations: tuple[str, ...] = ()


class ObservationInterval(FrozenModel):
    driver_id: UUID
    start_observation_index: int = Field(ge=0)
    end_observation_index: int = Field(ge=0)
    started_at: datetime
    ended_at: datetime
    elapsed_seconds: float = Field(gt=0)
    geodesic_distance_meters: float = Field(ge=0)
    estimated_speed_kmh: float | None = Field(default=None, ge=0)
    bearing_degrees: float | None = Field(default=None, ge=0, lt=360)
    quality_flags: tuple[str, ...] = ()
    usable_for_statistics: bool = True
    classification: ActivityClassification = ActivityClassification.UNKNOWN


class SamplingEstimate(FrozenModel):
    status: Literal["ESTIMATED", "INSUFFICIENT_DATA"]
    interval_count: int = Field(ge=0)
    intervals_used: int = Field(ge=0)
    median_interval_seconds: float | None = Field(default=None, ge=0)
    minimum_interval_seconds: float | None = Field(default=None, ge=0)
    maximum_interval_seconds: float | None = Field(default=None, ge=0)
    quantiles_seconds: dict[str, float] = Field(default_factory=dict)
    variability_seconds: float | None = Field(default=None, ge=0)
    reliability: EvidenceQuality
    limitations: tuple[str, ...] = ()


class MovementAttributes(FrozenModel):
    interval_count: int = Field(ge=1)
    estimated_distance_meters: float = Field(ge=0)
    time_weighted_average_speed_kmh: float = Field(ge=0)
    maximum_interval_estimated_speed_kmh: float = Field(ge=0)
    start_latitude: float = Field(ge=-90, le=90)
    start_longitude: float = Field(ge=-180, le=180)
    end_latitude: float = Field(ge=-90, le=90)
    end_longitude: float = Field(ge=-180, le=180)


class StopAttributes(FrozenModel):
    observation_count: int = Field(ge=2)
    center_latitude: float = Field(ge=-90, le=90)
    center_longitude: float = Field(ge=-180, le=180)
    maximum_deviation_meters: float = Field(ge=0)
    radius_meters: float = Field(gt=0)
    left_boundary_uncertainty: bool
    right_boundary_uncertainty: bool


class GapAttributes(FrozenModel):
    elapsed_gap_seconds: float = Field(gt=0)
    displacement_meters: float = Field(ge=0)
    estimated_sampling_interval_seconds: float | None = Field(default=None, ge=0)
    applied_gap_threshold_seconds: float = Field(gt=0)
    cause: Literal["UNKNOWN"] = "UNKNOWN"


class OutlierAttributes(FrozenModel):
    detection_kind: Literal["ISOLATED_RETURN_COORDINATE"]
    suspicious_speed_kmh: float = Field(ge=0)
    minimum_jump_meters: float = Field(gt=0)
    return_distance_meters: float = Field(ge=0)


EventAttributes = MovementAttributes | StopAttributes | GapAttributes | OutlierAttributes


class AnalyzedEvent(FrozenModel):
    event_id: UUID
    driver_id: UUID
    event_type: Literal["MOVEMENT", "STOP", "OBSERVATION_GAP", "GPS_OUTLIER"]
    started_at: datetime
    ended_at: datetime
    duration_seconds: float = Field(ge=0)
    distance_meters: float | None = Field(default=None, ge=0)
    start_latitude: float | None = Field(default=None, ge=-90, le=90)
    start_longitude: float | None = Field(default=None, ge=-180, le=180)
    end_latitude: float | None = Field(default=None, ge=-90, le=90)
    end_longitude: float | None = Field(default=None, ge=-180, le=180)
    evidence_quality: EvidenceQuality
    attributes: EventAttributes
    evidence: tuple[EvidenceReference, ...]
    algorithm_id: str
    algorithm_version: str

    @model_validator(mode="after")
    def duration_matches_event_bounds(self) -> "AnalyzedEvent":
        elapsed = (self.ended_at - self.started_at).total_seconds()
        if elapsed < 0:
            raise ValueError("ended_at must be at or after started_at")
        if abs(elapsed - self.duration_seconds) > 1e-6:
            raise ValueError("duration_seconds must match event timestamps")
        return self


class DataQualityIssue(FrozenModel):
    code: str
    message: str
    severity: Literal["WARNING", "ERROR"]
    input_record_index: int | None = Field(default=None, ge=0)
    driver_id: UUID | None = None
    recorded_at: datetime | None = None


class DriverStatistics(FrozenModel):
    driver_id: UUID
    raw_observation_count: int = Field(ge=0)
    accepted_observation_count: int = Field(ge=0)
    invalid_observation_count: int = Field(ge=0)
    observation_interval_count: int = Field(ge=0)
    historical_start_at: datetime | None = None
    historical_end_at: datetime | None = None
    observation_horizon_seconds: float = Field(ge=0)
    sampling_estimate: SamplingEstimate
    observed_movement_duration_seconds: float = Field(ge=0)
    observed_stop_duration_seconds: float = Field(ge=0)
    observation_gap_duration_seconds: float = Field(ge=0)
    unknown_or_unreliable_duration_seconds: float = Field(ge=0)
    estimated_observed_movement_distance_meters: float = Field(ge=0)
    average_estimated_movement_speed_kmh: float | None = Field(default=None, ge=0)
    maximum_reliable_interval_speed_kmh: float | None = Field(default=None, ge=0)
    movement_segment_count: int = Field(ge=0)
    stop_count: int = Field(ge=0)
    observation_gap_count: int = Field(ge=0)
    gps_outlier_count: int = Field(ge=0)
    usable_interval_count: int = Field(ge=0)
    unusable_interval_count: int = Field(ge=0)


class AnalysisManifest(FrozenModel):
    analyzer_version: str
    configuration_schema_version: str
    event_schema_version: str
    effective_analysis_configuration: AnalysisConfig
    analysis_config_hash: SHA256Hex
    detector_versions: dict[str, dict[str, str]]
    test_environment_id: UUID | None = None
    dataset_revision: int | None = None
    input_observations_checksum: SHA256Hex
    semantic_result_checksum: SHA256Hex
    execution_duration_seconds: float = Field(ge=0)
    execution_started_at: datetime
    execution_finished_at: datetime


class DatasetStatistics(FrozenModel):
    input_driver_count: int = Field(ge=0)
    successfully_analyzed_driver_count: int = Field(ge=0)
    insufficient_data_driver_count: int = Field(ge=0)
    total_raw_observations: int = Field(ge=0)
    detected_events_by_type: dict[str, int]
    total_usable_intervals: int = Field(ge=0)
    total_unusable_intervals: int = Field(ge=0)
    aggregated_observed_movement_distance_meters: float = Field(ge=0)
    data_quality_warning_count: int = Field(ge=0)


class AnalysisResult(FrozenModel):
    manifest: AnalysisManifest
    events: tuple[AnalyzedEvent, ...]
    driver_statistics: tuple[DriverStatistics, ...]
    dataset_statistics: DatasetStatistics
    data_quality_issues: tuple[DataQualityIssue, ...]
    intervals: tuple[ObservationInterval, ...] = ()


RawObservation = GPSObservation | dict[str, object]
