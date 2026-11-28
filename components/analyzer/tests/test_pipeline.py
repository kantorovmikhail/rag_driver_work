from datetime import datetime, timedelta, timezone
from uuid import uuid4

from components.analyzer.engine import AnalysisConfig, AnalysisContext, AnalysisEngine, GPSObservation
from pydantic import ValidationError
import pytest


def _track(driver_id, seconds: list[int], longitudes: list[float]) -> list[GPSObservation]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=0,
            longitude=longitude,
        )
        for second, longitude in zip(seconds, longitudes)
    ]


def test_invalid_duplicates_unordered_and_empty_input_are_reported() -> None:
    driver_id = uuid4()
    ordered = _track(driver_id, [0, 60], [0, 0.001])
    invalid = {
        "driver_id": str(driver_id),
        "recorded_at": "2026-01-01T00:02:00Z",
        "latitude": 91,
        "longitude": 0,
    }
    duplicated = ordered + [ordered[0]]
    result = AnalysisEngine(AnalysisConfig()).analyze([ordered[1], ordered[0], invalid, *duplicated])
    codes = {issue.code for issue in result.data_quality_issues}
    assert {"OBSERVATIONS_REORDERED", "INVALID_OBSERVATION", "DUPLICATE_TIMESTAMP"} <= codes
    assert result.driver_statistics[0].accepted_observation_count == 0
    assert not result.events
    assert AnalysisEngine(AnalysisConfig()).analyze([]).driver_statistics == ()


def test_multiple_drivers_deterministic_order_and_checksums() -> None:
    first_id, second_id = uuid4(), uuid4()
    observations = (
        _track(second_id, [0, 60], [0, 0.001])
        + _track(first_id, [0, 60], [0, 0.002])
    )
    context = AnalysisContext(dataset_revision=3)
    engine = AnalysisEngine(AnalysisConfig())
    first = engine.analyze(observations, context)
    second = engine.analyze(observations, context)
    assert first.manifest.semantic_result_checksum == second.manifest.semantic_result_checksum
    assert [stat.driver_id for stat in first.driver_statistics] == sorted(
        [first_id, second_id], key=str
    )
    assert [event.event_id for event in first.events] == [
        event.event_id for event in second.events
    ]
    assert first.manifest.dataset_revision == 3


def test_effective_config_hash_changes_and_source_is_immutable() -> None:
    driver_id = uuid4()
    observations = _track(driver_id, [0, 60], [0, 0.001])
    original_timestamp = observations[0].recorded_at
    first = AnalysisEngine(AnalysisConfig()).analyze(observations)
    changed = AnalysisConfig.model_validate({
        **AnalysisConfig().model_dump(mode="python"),
        "movement_detection": {"minimum_speed_kmh": 7, "minimum_duration_seconds": 60},
    })
    second = AnalysisEngine(changed).analyze(observations)
    assert first.manifest.analysis_config_hash != second.manifest.analysis_config_hash
    assert observations[0].recorded_at == original_timestamp


def test_primary_timeline_accounting_reconciles_horizon() -> None:
    driver_id = uuid4()
    observations = _track(driver_id, [0, 60, 120, 420, 480], [0, .002, .004, .02, .022])
    stats = AnalysisEngine(AnalysisConfig()).analyze(observations).driver_statistics[0]
    assert stats.observation_horizon_seconds == (
        stats.observed_movement_duration_seconds
        + stats.observed_stop_duration_seconds
        + stats.observation_gap_duration_seconds
        + stats.unknown_or_unreliable_duration_seconds
    )
    assert stats.observation_interval_count == 4


def test_movement_average_is_time_weighted() -> None:
    driver_id = uuid4()
    observations = _track(driver_id, [0, 60, 180], [0, 0.0025, 0.00625])
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    movement = next(event for event in result.events if event.event_type == "MOVEMENT")
    assert movement.duration_seconds == 180
    assert movement.attributes.time_weighted_average_speed_kmh == pytest.approx(
        movement.attributes.estimated_distance_meters / 180 * 3.6
    )
    assert movement.attributes.time_weighted_average_speed_kmh < (
        movement.attributes.maximum_interval_estimated_speed_kmh
    )


def test_single_extreme_displacement_is_excluded_from_reliable_metrics() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 4, 21, 49, tzinfo=timezone.utc)
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=60 * index),
            latitude=latitude,
            longitude=longitude,
        )
        for index, (latitude, longitude) in enumerate((
            (49.81977195, 73.09678323),
            (49.81183204, 73.10235387),
            (51.16936925, 71.44905144),
            (51.17036925, 71.44905144),
        ))
    ]

    result = AnalysisEngine(AnalysisConfig()).analyze(
        observations,
        include_intervals=True,
    )
    stats = result.driver_statistics[0]
    extreme = next(
        interval
        for interval in result.intervals
        if interval.geodesic_distance_meters > 150_000
    )

    assert extreme.usable_for_statistics is False
    assert extreme.classification.value == "UNKNOWN"
    assert "UNRELIABLE_DISPLACEMENT" in extreme.quality_flags
    assert stats.unknown_or_unreliable_duration_seconds >= 60
    assert stats.estimated_observed_movement_distance_meters < 150_000
    assert stats.maximum_reliable_interval_speed_kmh is not None
    assert stats.maximum_reliable_interval_speed_kmh < 150
    assert any(
        issue.code == "UNRELIABLE_DISPLACEMENT_INTERVAL"
        for issue in result.data_quality_issues
    )


def test_plausible_speeding_interval_remains_reliable() -> None:
    driver_id = uuid4()
    observations = _track(
        driver_id,
        [0, 60, 120],
        [0, 0.01, 0.02],
    )
    result = AnalysisEngine(AnalysisConfig()).analyze(
        observations,
        include_intervals=True,
    )

    assert all(
        interval.usable_for_statistics
        for interval in result.intervals
    )
    assert all(
        "UNRELIABLE_DISPLACEMENT" not in interval.quality_flags
        for interval in result.intervals
    )


def test_config_rejects_invalid_values_and_unknown_timezone() -> None:
    with pytest.raises(ValidationError):
        AnalysisConfig.model_validate({
            "gap_detection": {"minimum_gap_seconds": 0}
        })
    with pytest.raises(ValidationError):
        AnalysisConfig.model_validate({"timezone": "Not/A_Timezone"})
