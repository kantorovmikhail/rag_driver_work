from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import json
import jsonschema
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SCHEMA_PATH = (
    Path(__file__).resolve().parents[3]
    / "contracts"
    / "schemas"
    / "generation-config.schema.json"
)


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RouteWaypoint(FrozenModel):
    name: str = Field(min_length=1)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RouteConfig(FrozenModel):
    type: Literal["PREDEFINED", "CUSTOM"]
    route_id: str | None = None
    waypoints: tuple[RouteWaypoint, ...] = ()


class DrivingRestPolicy(FrozenModel):
    max_continuous_driving_minutes: int = 270
    minimum_break_minutes: int = 45
    split_break_15_plus_30_minutes: bool = False
    standard_daily_driving_minutes: int = 540
    extended_daily_driving_minutes: int = 600
    max_extended_days_per_week: int = 2
    weekly_driving_minutes: int = 3360
    two_week_driving_minutes: int = 5400
    regular_daily_rest_minutes: int = 660
    split_daily_rest_180_plus_540_minutes: bool = False
    regular_weekly_rest_minutes: int = 2700
    allow_reduced_weekly_rest: bool = False
    reduced_weekly_rest_minutes: int = 1440

    @model_validator(mode="after")
    def reject_reduced_weekly_rest(self) -> "DrivingRestPolicy":
        if self.allow_reduced_weekly_rest:
            raise ValueError("Reduced weekly rest is disabled")
        if self.split_break_15_plus_30_minutes:
            raise ValueError("Split breaks are disabled")
        if self.split_daily_rest_180_plus_540_minutes:
            raise ValueError("Split daily rest is disabled")
        return self


class SpeedLimits(FrozenModel):
    motorway_kmh: float = Field(gt=0)
    divided_road_kmh: float = Field(gt=0)
    other_road_kmh: float = Field(gt=0)
    urban_kmh: float = Field(gt=0)


class GPSFailures(FrozenModel):
    frequency_per_driving_hour: float = Field(ge=0)
    duration_seconds_min: int = Field(ge=0)
    duration_seconds_max: int = Field(ge=0)

    @model_validator(mode="after")
    def durations_valid(self) -> "GPSFailures":
        if self.duration_seconds_max < self.duration_seconds_min:
            raise ValueError("GPS failure maximum duration is below minimum")
        return self


class SpeedingConfig(FrozenModel):
    frequency_per_driving_hour: float = Field(ge=0)
    duration_seconds_min: int = Field(ge=1)
    duration_seconds_max: int = Field(ge=1)
    magnitude_kmh: float = Field(ge=0)

    @model_validator(mode="after")
    def durations_valid(self) -> "SpeedingConfig":
        if self.duration_seconds_max < self.duration_seconds_min:
            raise ValueError("Speeding maximum duration is below minimum")
        return self


class PositioningError(FrozenModel):
    horizontal_error_meters: float = Field(ge=0)
    include_stationary_variation: bool


class FinishCondition(FrozenModel):
    type: Literal["END_OF_ROUTE", "END_TIME", "TOTAL_DISTANCE_METERS"]
    end_at: datetime | None = None
    total_distance_meters: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def required_fields(self) -> "FinishCondition":
        if self.type == "END_TIME" and self.end_at is None:
            raise ValueError("END_TIME requires end_at")
        if self.type == "TOTAL_DISTANCE_METERS" and self.total_distance_meters is None:
            raise ValueError("TOTAL_DISTANCE_METERS requires total_distance_meters")
        return self


class CustomProfile(FrozenModel):
    target_speed_kmh: float | None = Field(default=None, ge=0)
    acceleration_mps2: float | None = Field(default=None, ge=0)
    deceleration_mps2: float | None = Field(default=None, ge=0)
    speed_variability_kmh: float | None = Field(default=None, ge=0)
    speeding_frequency_per_driving_hour: float | None = Field(default=None, ge=0)


class ProfileProbabilities(FrozenModel):
    calm: int = Field(default=30, ge=0, le=100)
    moderate: int = Field(default=50, ge=0, le=100)
    aggressive: int = Field(default=20, ge=0, le=100)

    @model_validator(mode="after")
    def probabilities_total_100(self) -> "ProfileProbabilities":
        if self.calm + self.moderate + self.aggressive != 100:
            raise ValueError("Random profile probabilities must total 100 percent")
        return self


class DriverProfileAssignment(FrozenModel):
    mode: Literal["UNIFORM", "INDIVIDUAL", "RANDOM"] = "UNIFORM"
    probabilities_percent: ProfileProbabilities = Field(
        default_factory=ProfileProbabilities
    )


class DriverOverride(FrozenModel):
    model_config = ConfigDict(extra="allow", frozen=True)
    driver_index: int = Field(ge=0)
    driving_profile: Literal[
        "CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM"
    ] | None = None
    custom_profile: CustomProfile | None = None


class GenerationConfig(FrozenModel):
    target_test_id: UUID
    start_at: datetime
    timezone: str
    driver_count: int = Field(ge=1, le=10000)
    gps_sampling_interval_seconds: int = Field(ge=1)
    route: RouteConfig
    driving_profile: Literal["CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM"]
    custom_profile: CustomProfile | None = None
    driving_rest_policy: DrivingRestPolicy
    speed_limits: SpeedLimits
    gps_failures: GPSFailures
    speeding: SpeedingConfig
    positioning_error: PositioningError
    random_seed: int = Field(ge=0)
    finish_condition: FinishCondition
    generation_mode: Literal["REPLACE", "APPEND"]
    profile_assignment: DriverProfileAssignment = Field(
        default_factory=DriverProfileAssignment
    )
    driver_overrides: tuple[DriverOverride, ...] = ()

    @model_validator(mode="after")
    def validate_profile_assignments(self) -> "GenerationConfig":
        indexes = [override.driver_index for override in self.driver_overrides]
        if len(indexes) != len(set(indexes)):
            raise ValueError("Driver override indexes must be unique")
        if any(index >= self.driver_count for index in indexes):
            raise ValueError("Driver override index is outside driver_count")
        if self.driving_profile == "CUSTOM" and (
            self.custom_profile is None
            or self.custom_profile.target_speed_kmh is None
        ):
            raise ValueError("CUSTOM profile requires custom_profile.target_speed_kmh")

        mode = self.profile_assignment.mode
        if mode not in ("INDIVIDUAL", "RANDOM"):
            return self
        profiles = {
            override.driver_index: override.driving_profile
            for override in self.driver_overrides
            if override.driving_profile is not None
        }
        if len(profiles) != self.driver_count:
            raise ValueError(
                f"{mode} profile assignment requires one profile per driver"
            )
        allowed_profiles = (
            ("CALM", "MODERATE", "AGGRESSIVE")
            if mode == "RANDOM"
            else ("CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM")
        )
        if any(profile not in allowed_profiles for profile in profiles.values()):
            raise ValueError(
                f"{mode} assignment contains an unsupported driving profile"
            )
        for override in self.driver_overrides:
            if override.driving_profile != "CUSTOM":
                continue
            custom = override.custom_profile or self.custom_profile
            if custom is None or custom.target_speed_kmh is None:
                raise ValueError(
                    "CUSTOM driver override requires custom_profile.target_speed_kmh"
                )
        return self

    @field_validator("timezone")
    @classmethod
    def timezone_valid(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value

    @field_validator("start_at")
    @classmethod
    def start_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("start_at must include timezone information")
        return value


def validate_generation_config(payload: dict[str, object]) -> GenerationConfig:
    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"Generation config schema not found: {SCHEMA_PATH}")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    normalized = dict(payload)
    finish_condition = normalized.get("finish_condition")
    if isinstance(finish_condition, dict):
        finish_condition = dict(finish_condition)
        finish_condition.pop("end_at", None) if finish_condition.get("end_at") is None else None
        finish_condition.pop("total_distance_meters", None) if finish_condition.get("total_distance_meters") is None else None
        normalized["finish_condition"] = finish_condition
    jsonschema.validate(instance=normalized, schema=schema)
    return GenerationConfig.model_validate(normalized)


def load_generation_config(path: str | Path) -> GenerationConfig:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_generation_config(payload)


def effective_config_for_driver(config: GenerationConfig, driver_index: int) -> GenerationConfig:
    if driver_index < 0 or driver_index >= config.driver_count:
        raise ValueError("driver_index outside configured driver count")
    override = next(
        (item for item in config.driver_overrides if item.driver_index == driver_index),
        None,
    )
    if override is None:
        return config
    payload = config.model_dump(mode="python")
    if override.driving_profile is not None:
        payload["driving_profile"] = override.driving_profile
    if override.custom_profile is not None:
        payload["custom_profile"] = override.custom_profile.model_dump(mode="python")
    for key, value in override.model_extra.items():
        payload[key] = value
    return GenerationConfig.model_validate(payload)
