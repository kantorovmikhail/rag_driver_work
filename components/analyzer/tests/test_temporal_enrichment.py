from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from engine import AnalysisConfig, AnalysisEngine
from engine.models import (
    ActivityClassification,
    AnalyzedEvent,
    EvidenceReference,
    ObservationReference,
    ObservationInterval,
)
from engine.temporal import build_temporal_summaries


def _interval(
    driver_id,
    start: datetime,
    source_index: int,
    duration_seconds: float,
    classification: ActivityClassification,
    *,
    usable: bool = True,
    distance_meters: float = 0,
) -> ObservationInterval:
    end = start + timedelta(seconds=duration_seconds)
    return ObservationInterval(
        driver_id=driver_id,
        start_observation_index=source_index,
        end_observation_index=source_index + 1,
        started_at=start,
        ended_at=end,
        elapsed_seconds=duration_seconds,
        geodesic_distance_meters=distance_meters,
        usable_for_statistics=usable,
        classification=classification,
    )


def _result(intervals, events=()):
    base = AnalysisEngine(AnalysisConfig()).analyze([])
    return base.model_copy(update={
        "intervals": tuple(intervals),
        "events": tuple(events),
    })


def test_interval_is_split_at_local_midnight_without_losing_duration():
    driver_id = uuid4()
    interval = _interval(
        driver_id,
        datetime(2026, 4, 4, 18, 59, tzinfo=timezone.utc),
        12,
        120,
        ActivityClassification.MOVEMENT,
        distance_meters=240,
    )

    summaries = build_temporal_summaries(_result([interval]))

    assert [item.local_date for item in summaries.daily_summaries] == [
        date(2026, 4, 4),
        date(2026, 4, 5),
    ]
    assert [item.movement_duration_seconds for item in summaries.daily_summaries] == [
        60,
        60,
    ]
    assert [item.movement_distance_meters for item in summaries.daily_summaries] == [
        120,
        120,
    ]
    assert [item.source_references[0].duration_seconds for item in summaries.daily_summaries] == [
        60,
        60,
    ]
    assert sum(
        item.movement_duration_seconds for item in summaries.daily_summaries
    ) == interval.elapsed_seconds
    assert summaries.driver_period_summaries[0].movement_duration_seconds == 120
    assert summaries.driver_period_summaries[0].movement_distance_meters == 240


def test_stop_threshold_boundary_splits_trip_but_subthreshold_stop_does_not():
    driver_id = uuid4()
    start = datetime(2026, 5, 1, tzinfo=timezone.utc)
    exact_threshold = _result([
        _interval(driver_id, start, 0, 60, ActivityClassification.MOVEMENT),
        _interval(driver_id, start + timedelta(seconds=60), 1, 60, ActivityClassification.STOP),
        _interval(driver_id, start + timedelta(seconds=120), 2, 60, ActivityClassification.STOP),
        _interval(driver_id, start + timedelta(seconds=180), 3, 60, ActivityClassification.MOVEMENT),
    ])
    below_threshold = _result([
        _interval(driver_id, start, 0, 60, ActivityClassification.MOVEMENT),
        _interval(driver_id, start + timedelta(seconds=60), 1, 59.5, ActivityClassification.STOP),
        _interval(driver_id, start + timedelta(seconds=119.5), 2, 59.5, ActivityClassification.STOP),
        _interval(driver_id, start + timedelta(seconds=179), 3, 60, ActivityClassification.MOVEMENT),
    ])

    split = build_temporal_summaries(
        exact_threshold, long_stop_threshold_minutes=2
    )
    joined = build_temporal_summaries(
        below_threshold, long_stop_threshold_minutes=2
    )

    assert len(split.inferred_trips) == 2
    assert all(trip.observed_stop_duration_seconds == 0 for trip in split.inferred_trips)
    assert len(joined.inferred_trips) == 1
    assert joined.inferred_trips[0].observed_stop_duration_seconds == 119
    assert not hasattr(joined.inferred_trips[0], "rest_duration_seconds")


def test_unknown_and_unusable_time_is_accounted_and_breaks_trips():
    driver_id = uuid4()
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    intervals = [
        _interval(driver_id, start, 0, 60, ActivityClassification.MOVEMENT),
        _interval(
            driver_id, start + timedelta(seconds=60), 1, 30,
            ActivityClassification.MOVEMENT, usable=False,
        ),
        _interval(
            driver_id, start + timedelta(seconds=90), 2, 40,
            ActivityClassification.UNKNOWN,
        ),
        _interval(
            driver_id, start + timedelta(seconds=130), 3, 90,
            ActivityClassification.OBSERVATION_GAP,
        ),
        _interval(
            driver_id, start + timedelta(seconds=220), 4, 60,
            ActivityClassification.MOVEMENT,
        ),
    ]

    summaries = build_temporal_summaries(_result(intervals))
    period = summaries.driver_period_summaries[0]

    assert period.movement_duration_seconds == 120
    assert period.unknown_duration_seconds == 70
    assert period.observation_gap_duration_seconds == 90
    assert period.observed_stop_duration_seconds == 0
    assert period.movement_duration_seconds + period.unknown_duration_seconds + (
        period.observation_gap_duration_seconds
    ) == sum(interval.elapsed_seconds for interval in intervals)
    assert period.unknown_interval_count == 2
    assert len(summaries.inferred_trips) == 2
    assert all(trip.unknown_duration_seconds == 0 for trip in summaries.inferred_trips)


def test_temporal_ids_are_stable_for_the_same_driver_date_and_source_range():
    driver_id = uuid4()
    interval = _interval(
        driver_id,
        datetime(2026, 7, 1, tzinfo=timezone.utc),
        4,
        60,
        ActivityClassification.MOVEMENT,
    )
    result = _result([interval])

    first = build_temporal_summaries(result)
    second = build_temporal_summaries(result)

    assert first.inferred_trips[0].trip_id == second.inferred_trips[0].trip_id
    assert first.daily_summaries[0].summary_id == second.daily_summaries[0].summary_id
    assert first.driver_period_summaries[0].summary_id == (
        second.driver_period_summaries[0].summary_id
    )


def test_event_overlays_do_not_add_timeline_duration_or_distance():
    driver_id = uuid4()
    interval = _interval(
        driver_id,
        datetime(2026, 8, 1, tzinfo=timezone.utc),
        0,
        60,
        ActivityClassification.MOVEMENT,
        distance_meters=321,
    )
    base_event = AnalyzedEvent(
        event_id=uuid4(),
        driver_id=driver_id,
        event_type="MOVEMENT",
        started_at=interval.started_at,
        ended_at=interval.ended_at,
        duration_seconds=60,
        distance_meters=321,
        evidence_quality="HIGH",
        attributes={
            "interval_count": 1,
            "estimated_distance_meters": 321,
            "time_weighted_average_speed_kmh": 19.26,
            "maximum_interval_estimated_speed_kmh": 19.26,
            "start_latitude": 0,
            "start_longitude": 0,
            "end_latitude": 0,
            "end_longitude": 0,
        },
        evidence=[EvidenceReference(
            observation_count=2,
            first_observation=ObservationReference(
                observation_index=0, recorded_at=interval.started_at
            ),
            last_observation=ObservationReference(
                observation_index=1, recorded_at=interval.ended_at
            ),
            rule="test source interval",
        )],
        algorithm_id="test",
        algorithm_version="1",
    )
    overlay_like_event = base_event.model_copy(update={
        "distance_meters": 100_000,
    })

    summaries = build_temporal_summaries(_result([interval], [base_event, overlay_like_event]))

    assert summaries.driver_period_summaries[0].movement_duration_seconds == 60
    assert summaries.driver_period_summaries[0].movement_distance_meters == 321
    assert summaries.driver_period_summaries[0].interval_count == 1
    assert summaries.driver_period_summaries[0].event_count == 1


@pytest.mark.parametrize("threshold", [0, -1, True])
def test_long_stop_threshold_must_be_a_positive_integer(threshold):
    with pytest.raises((TypeError, ValueError)):
        build_temporal_summaries(_result([]), long_stop_threshold_minutes=threshold)
