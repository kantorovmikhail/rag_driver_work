from datetime import datetime, timedelta, timezone
from uuid import uuid4

from components.analyzer.engine import AnalysisConfig, AnalysisEngine, GPSObservation
from components.analyzer.engine.sampling import MedianSamplingIntervalEstimator


def _observations(seconds: list[int]) -> list[GPSObservation]:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=0,
            longitude=index * 0.0025,
        )
        for index, second in enumerate(seconds)
    ]


def test_median_sampling_estimator_reports_quantiles_and_sparse_data() -> None:
    estimate = MedianSamplingIntervalEstimator().estimate([60, 60, 120, 60, 180])
    assert estimate.status == "ESTIMATED"
    assert estimate.median_interval_seconds == 60
    assert estimate.minimum_interval_seconds == 60
    assert estimate.maximum_interval_seconds == 180
    assert estimate.quantiles_seconds["p50"] == 60
    empty = MedianSamplingIntervalEstimator().estimate([])
    assert empty.status == "INSUFFICIENT_DATA"


def test_gap_threshold_is_strictly_greater_than_effective_threshold() -> None:
    config = AnalysisConfig()
    exact = AnalysisEngine(config).analyze(_observations([0, 60, 120, 300]))
    assert not [event for event in exact.events if event.event_type == "OBSERVATION_GAP"]

    above = AnalysisEngine(config).analyze(_observations([0, 60, 120, 301]))
    gaps = [event for event in above.events if event.event_type == "OBSERVATION_GAP"]
    assert len(gaps) == 1
    assert gaps[0].duration_seconds == 181


def test_gap_is_not_counted_as_movement_distance_or_speed() -> None:
    observations = _observations([0, 60, 360, 420])
    config = AnalysisConfig()
    result = AnalysisEngine(config).analyze(observations)
    stats = result.driver_statistics[0]
    assert stats.observation_gap_duration_seconds == 300
    assert stats.observed_movement_duration_seconds == 120
    assert stats.unknown_or_unreliable_duration_seconds == 0
    assert sum(
        event.distance_meters or 0
        for event in result.events
        if event.event_type == "MOVEMENT"
    ) == stats.estimated_observed_movement_distance_meters
