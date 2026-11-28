from dataclasses import dataclass
from collections.abc import Sequence

from ..configuration import MovementDetectionConfig
from ..models import ObservationInterval


@dataclass(frozen=True)
class ThresholdMovementFinding:
    first_interval_index: int
    last_interval_index: int


class ThresholdMovementDetector:
    def detect(
        self,
        intervals: Sequence[ObservationInterval],
        blocked_interval_indices: set[int],
        stop_interval_indices: set[int],
        config: MovementDetectionConfig,
    ) -> list[ThresholdMovementFinding]:
        candidates: list[ThresholdMovementFinding] = []
        start: int | None = None
        for index, interval in enumerate(intervals):
            qualifies = (
                interval.usable_for_statistics
                and index not in blocked_interval_indices
                and index not in stop_interval_indices
                and interval.estimated_speed_kmh is not None
                and interval.estimated_speed_kmh >= config.minimum_speed_kmh
            )
            if qualifies and start is None:
                start = index
            elif not qualifies and start is not None:
                _append_if_long_enough(candidates, intervals, start, index - 1, config)
                start = None
        if start is not None:
            _append_if_long_enough(candidates, intervals, start, len(intervals) - 1, config)
        return candidates


def _append_if_long_enough(
    candidates: list[ThresholdMovementFinding],
    intervals: Sequence[ObservationInterval],
    first: int,
    last: int,
    config: MovementDetectionConfig,
) -> None:
    duration = sum(intervals[index].elapsed_seconds for index in range(first, last + 1))
    if duration >= config.minimum_duration_seconds:
        candidates.append(ThresholdMovementFinding(first, last))
