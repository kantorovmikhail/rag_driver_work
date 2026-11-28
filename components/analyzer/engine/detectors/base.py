from collections.abc import Sequence
from typing import Protocol

from ..configuration import (
    GapDetectionConfig,
    MovementDetectionConfig,
    OutlierDetectionConfig,
    StopDetectionConfig,
)
from ..models import GPSObservation, ObservationInterval, SamplingEstimate


class GapCandidate(Protocol):
    interval_index: int
    threshold_seconds: float


class OutlierCandidate(Protocol):
    observation_index: int
    first_interval_index: int
    jump_distance_meters: float
    return_distance_meters: float


class StopCandidate(Protocol):
    first_observation_index: int
    last_observation_index: int
    center_latitude: float
    center_longitude: float
    maximum_deviation_meters: float


class MovementCandidate(Protocol):
    first_interval_index: int
    last_interval_index: int


class GapDetector(Protocol):
    def detect(
        self,
        intervals: Sequence[ObservationInterval],
        estimate: SamplingEstimate,
        config: GapDetectionConfig,
    ) -> list[GapCandidate]: ...


class OutlierDetector(Protocol):
    def detect(
        self,
        observations: Sequence[GPSObservation],
        intervals: Sequence[ObservationInterval],
        blocked_interval_indices: set[int],
        config: OutlierDetectionConfig,
    ) -> list[OutlierCandidate]: ...


class StopDetector(Protocol):
    def detect(
        self,
        observations: Sequence[GPSObservation],
        blocked_interval_indices: set[int],
        config: StopDetectionConfig,
    ) -> list[StopCandidate]: ...


class MovementDetector(Protocol):
    def detect(
        self,
        intervals: Sequence[ObservationInterval],
        blocked_interval_indices: set[int],
        stop_interval_indices: set[int],
        config: MovementDetectionConfig,
    ) -> list[MovementCandidate]: ...
