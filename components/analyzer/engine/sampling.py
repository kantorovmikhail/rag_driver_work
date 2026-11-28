from collections.abc import Sequence
from typing import Protocol

from .models import EvidenceQuality, SamplingEstimate


class SamplingIntervalEstimator(Protocol):
    def estimate(self, intervals_seconds: Sequence[float]) -> SamplingEstimate: ...


class MedianSamplingIntervalEstimator:
    def estimate(self, intervals_seconds: Sequence[float]) -> SamplingEstimate:
        values = sorted(value for value in intervals_seconds if value > 0)
        count = len(values)
        if count == 0:
            return SamplingEstimate(
                status="INSUFFICIENT_DATA",
                interval_count=0,
                intervals_used=0,
                reliability=EvidenceQuality.UNKNOWN,
                limitations=("At least one valid observation interval is required.",),
            )
        median = _quantile(values, 0.5)
        q1 = _quantile(values, 0.25)
        q3 = _quantile(values, 0.75)
        reliability = (
            EvidenceQuality.HIGH if count >= 20
            else EvidenceQuality.MEDIUM if count >= 5
            else EvidenceQuality.LOW
        )
        limitations = (
            ("Long missing-observation intervals may inflate the estimated cadence.",)
            if count > 0 and max(values) > median * 10
            else ()
        )
        return SamplingEstimate(
            status="ESTIMATED",
            interval_count=count,
            intervals_used=count,
            median_interval_seconds=median,
            minimum_interval_seconds=values[0],
            maximum_interval_seconds=values[-1],
            quantiles_seconds={
                "p25": q1,
                "p50": median,
                "p75": q3,
                "p90": _quantile(values, 0.9),
            },
            variability_seconds=q3 - q1,
            reliability=reliability,
            limitations=limitations,
        )


def _quantile(values: Sequence[float], quantile: float) -> float:
    position = (len(values) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    weight = position - lower
    return values[lower] * (1 - weight) + values[upper] * weight
