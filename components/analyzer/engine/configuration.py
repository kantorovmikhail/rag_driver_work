import json
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .version import CONFIGURATION_SCHEMA_VERSION


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SamplingConfig(FrozenModel):
    method: Literal["median"] = "median"


class GapDetectionConfig(FrozenModel):
    minimum_gap_seconds: float = Field(default=180, gt=0, le=604800)
    median_interval_multiplier: float = Field(default=3.0, gt=1, le=100)


class StopDetectionConfig(FrozenModel):
    radius_meters: float = Field(default=50, gt=0, le=10000)
    minimum_duration_seconds: float = Field(default=300, gt=0, le=604800)
    minimum_observations: int = Field(default=3, ge=2, le=100000)


class MovementDetectionConfig(FrozenModel):
    minimum_speed_kmh: float = Field(default=5, gt=0, le=300)
    minimum_duration_seconds: float = Field(default=60, gt=0, le=604800)


class OutlierDetectionConfig(FrozenModel):
    suspicious_speed_kmh: float = Field(default=150, gt=0, le=1000)
    minimum_jump_meters: float = Field(default=200, gt=0, le=100000)
    return_radius_meters: float = Field(default=100, gt=0, le=10000)

    @model_validator(mode="after")
    def return_radius_below_jump_threshold(self) -> "OutlierDetectionConfig":
        if self.return_radius_meters >= self.minimum_jump_meters:
            raise ValueError("return_radius_meters must be below minimum_jump_meters")
        return self


class ChunkingConfig(FrozenModel):
    strategy_id: Literal["hierarchical-baseline", "hierarchical-enriched"] = (
        "hierarchical-baseline"
    )
    strategy_version: Literal["1.0.0"] = "1.0.0"


class AnalysisConfig(FrozenModel):
    schema_version: Literal["1.0.0"] = CONFIGURATION_SCHEMA_VERSION
    timezone: str = "Asia/Almaty"
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    gap_detection: GapDetectionConfig = Field(default_factory=GapDetectionConfig)
    stop_detection: StopDetectionConfig = Field(default_factory=StopDetectionConfig)
    movement_detection: MovementDetectionConfig = Field(default_factory=MovementDetectionConfig)
    outlier_detection: OutlierDetectionConfig = Field(default_factory=OutlierDetectionConfig)
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)

    @field_validator("timezone")
    @classmethod
    def timezone_must_exist(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError(f"Unknown IANA timezone: {value}") from error
        return value


def load_analysis_config(path: str | Path) -> AnalysisConfig:
    config_path = Path(path)
    text = config_path.read_text(encoding="utf-8")
    if config_path.suffix.lower() == ".json":
        payload = json.loads(text)
    else:
        payload = yaml.safe_load(text)
    if not isinstance(payload, dict):
        raise ValueError("Analysis configuration must be a mapping")
    return AnalysisConfig.model_validate(payload)
