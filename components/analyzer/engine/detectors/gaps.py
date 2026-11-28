from dataclasses import dataclass
from collections.abc import Sequence

from ..configuration import GapDetectionConfig
from ..models import ObservationInterval, SamplingEstimate


@dataclass(frozen=True)
class GapFinding:
    interval_index: int
    threshold_seconds: float


class MedianMultiplierGapDetector:
    def detect(
        self,
        intervals: Sequence[ObservationInterval],
        estimate: SamplingEstimate,
        config: GapDetectionConfig,
    ) -> list[GapFinding]:
        multiplier_threshold = (
            (estimate.median_interval_seconds or 0) * config.median_interval_multiplier
        )
        threshold = max(config.minimum_gap_seconds, multiplier_threshold)
        return [
            GapFinding(index, threshold)
            for index, interval in enumerate(intervals)
            if interval.elapsed_seconds > threshold
        ]
