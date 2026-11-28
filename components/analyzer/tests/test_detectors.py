from datetime import datetime, timedelta, timezone
from uuid import uuid4

from components.analyzer.engine import AnalysisConfig, AnalysisEngine, GPSObservation


def _track(offsets_meters: list[float], spacing_seconds: int = 150) -> list[GPSObservation]:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=index * spacing_seconds),
            latitude=0,
            longitude=distance / 111_319.49,
        )
        for index, distance in enumerate(offsets_meters)
    ]


def test_stop_detects_stationary_trace_and_respects_exact_duration() -> None:
    result = AnalysisEngine(AnalysisConfig()).analyze(_track([0, 3, -2], 150))
    stops = [event for event in result.events if event.event_type == "STOP"]
    assert len(stops) == 1
    assert stops[0].duration_seconds == 300
    assert stops[0].attributes.observation_count == 3
    assert stops[0].attributes.left_boundary_uncertainty
    assert stops[0].attributes.right_boundary_uncertainty


def test_stop_groups_do_not_bridge_an_observation_gap() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    seconds = [0, 150, 300, 1200, 1350, 1500]
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=0,
            longitude=index * 0.00001,
        )
        for index, second in enumerate(seconds)
    ]
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    assert sum(event.event_type == "STOP" for event in result.events) == 2
    assert sum(event.event_type == "OBSERVATION_GAP" for event in result.events) == 1


def test_movement_segments_are_split_at_confirmed_stop() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    seconds = [0, 60, 120, 180, 300, 420, 540, 660, 720, 780]
    longitudes = [0, .0025, .005, .005, .00501, .00499, .005, .005, .0075, .01]
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=0,
            longitude=longitude,
        )
        for second, longitude in zip(seconds, longitudes)
    ]
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    movements = [event for event in result.events if event.event_type == "MOVEMENT"]
    assert len(movements) == 2
    assert sum(event.event_type == "STOP" for event in result.events) == 1


def test_slow_continuous_displacement_is_not_a_single_long_stop() -> None:
    observations = _track([index * 20 for index in range(13)], 60)
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    assert not [event for event in result.events if event.event_type == "STOP"]
    assert not [event for event in result.events if event.event_type == "MOVEMENT"]
    assert result.driver_statistics[0].unknown_or_unreliable_duration_seconds == 720


def test_isolated_jump_and_return_is_a_gps_outlier() -> None:
    observations = _track([0, 2_000, 1], 30)
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    outliers = [event for event in result.events if event.event_type == "GPS_OUTLIER"]
    assert len(outliers) == 1
    assert outliers[0].attributes.detection_kind == "ISOLATED_RETURN_COORDINATE"
    assert result.driver_statistics[0].unknown_or_unreliable_duration_seconds == 60


def test_high_speed_alone_is_suspicious_not_a_confirmed_outlier() -> None:
    observations = _track([0, 3_000], 30)
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    assert not [event for event in result.events if event.event_type == "GPS_OUTLIER"]
    assert any(issue.code == "SUSPICIOUS_INTERVAL_SPEED" for issue in result.data_quality_issues)
    assert any(issue.code == "UNRELIABLE_DISPLACEMENT_INTERVAL" for issue in result.data_quality_issues)
    assert result.driver_statistics[0].usable_interval_count == 0


def test_large_displacement_across_a_gap_is_not_a_gps_outlier() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    seconds = [0, 30, 60, 660, 690]
    longitudes = [0, .001, .002, .03, .031]
    observations = [
        GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=second),
            latitude=0,
            longitude=longitude,
        )
        for second, longitude in zip(seconds, longitudes)
    ]
    result = AnalysisEngine(AnalysisConfig()).analyze(observations)
    assert sum(event.event_type == "OBSERVATION_GAP" for event in result.events) == 1
    assert not [event for event in result.events if event.event_type == "GPS_OUTLIER"]
