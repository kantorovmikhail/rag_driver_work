from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Literal, TypeAlias
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from .models import (
    ActivityClassification,
    AnalysisResult,
    AnalyzedEvent,
    ObservationInterval,
)

_TEMPORAL_NAMESPACE = UUID("6bf68736-d272-5c53-b781-5c373682b84e")
_BASE_EVENT_TYPES = frozenset({"MOVEMENT", "STOP", "OBSERVATION_GAP"})


@dataclass(frozen=True)
class TemporalSourceReference:
    driver_id: UUID
    start_observation_index: int
    end_observation_index: int
    started_at: datetime
    ended_at: datetime
    duration_seconds: float
    classification: Literal["movement", "observed_stop", "gap", "unknown"]


@dataclass(frozen=True)
class InferredTrip:
    trip_id: UUID
    driver_id: UUID
    local_start_date: date
    started_at: datetime
    ended_at: datetime
    movement_duration_seconds: float
    observed_stop_duration_seconds: float
    observation_gap_duration_seconds: float
    unknown_duration_seconds: float
    movement_distance_meters: float
    interval_count: int
    movement_interval_count: int
    observed_stop_interval_count: int
    source_references: tuple[TemporalSourceReference, ...]
    event_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class DailySummary:
    summary_id: UUID
    driver_id: UUID
    local_date: date
    started_at: datetime
    ended_at: datetime
    movement_duration_seconds: float
    observed_stop_duration_seconds: float
    observation_gap_duration_seconds: float
    unknown_duration_seconds: float
    movement_distance_meters: float
    interval_count: int
    movement_interval_count: int
    observed_stop_interval_count: int
    observation_gap_interval_count: int
    unknown_interval_count: int
    event_count: int
    event_ids: tuple[UUID, ...]
    inferred_trip_ids: tuple[UUID, ...]
    source_references: tuple[TemporalSourceReference, ...]


@dataclass(frozen=True)
class DriverPeriodSummary:
    summary_id: UUID
    driver_id: UUID
    period_start_date: date
    period_end_date: date
    started_at: datetime
    ended_at: datetime
    movement_duration_seconds: float
    observed_stop_duration_seconds: float
    observation_gap_duration_seconds: float
    unknown_duration_seconds: float
    movement_distance_meters: float
    interval_count: int
    movement_interval_count: int
    observed_stop_interval_count: int
    observation_gap_interval_count: int
    unknown_interval_count: int
    event_count: int
    event_ids: tuple[UUID, ...]
    inferred_trip_ids: tuple[UUID, ...]
    source_references: tuple[TemporalSourceReference, ...]


@dataclass(frozen=True)
class TemporalSummaryResult:
    timezone_name: str
    long_stop_threshold_minutes: int
    inferred_trips: tuple[InferredTrip, ...]
    daily_summaries: tuple[DailySummary, ...]
    driver_period_summaries: tuple[DriverPeriodSummary, ...]


@dataclass(frozen=True)
class _IntervalSlice:
    interval: ObservationInterval
    local_date: date
    started_at: datetime
    ended_at: datetime
    duration_seconds: float
    distance_meters: float
    category: Literal["movement", "observed_stop", "gap", "unknown"]


_Category: TypeAlias = Literal["movement", "observed_stop", "gap", "unknown"]


def build_temporal_summaries(
    result: AnalysisResult,
    *,
    timezone_name: str = "Asia/Almaty",
    long_stop_threshold_minutes: int = 120,
) -> TemporalSummaryResult:
    """Aggregate the result's base observation intervals into local-time summaries."""
    if isinstance(long_stop_threshold_minutes, bool) or not isinstance(
        long_stop_threshold_minutes, int
    ):
        raise TypeError("long_stop_threshold_minutes must be an integer")
    if long_stop_threshold_minutes <= 0:
        raise ValueError("long_stop_threshold_minutes must be a positive integer")
    zone = ZoneInfo(timezone_name)
    intervals = tuple(sorted(
        result.intervals,
        key=lambda item: (
            str(item.driver_id),
            item.started_at.astimezone(timezone.utc),
            item.start_observation_index,
            item.end_observation_index,
        ),
    ))
    for interval in intervals:
        _validate_interval(interval)

    slices = tuple(
        interval_slice
        for interval in intervals
        for interval_slice in _split_at_local_midnight(interval, zone)
    )
    events_by_driver = _base_events_by_driver(result.events)
    trips = _build_trips(intervals, events_by_driver, zone, long_stop_threshold_minutes)
    daily = _build_daily_summaries(slices, events_by_driver, trips)
    periods = _build_period_summaries(intervals, slices, events_by_driver, trips)
    return TemporalSummaryResult(
        timezone_name=timezone_name,
        long_stop_threshold_minutes=long_stop_threshold_minutes,
        inferred_trips=tuple(trips),
        daily_summaries=tuple(daily),
        driver_period_summaries=tuple(periods),
    )


def _validate_interval(interval: ObservationInterval) -> None:
    start = interval.started_at
    end = interval.ended_at
    if (
        start.tzinfo is None
        or start.utcoffset() is None
        or end.tzinfo is None
        or end.utcoffset() is None
    ):
        raise ValueError("observation interval timestamps must be timezone-aware")
    elapsed = (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds()
    if elapsed <= 0:
        raise ValueError("observation interval must end after it starts")
    if abs(elapsed - interval.elapsed_seconds) > 1e-6:
        raise ValueError("elapsed_seconds must match the observation interval timestamps")


def _category(interval: ObservationInterval) -> _Category:
    if not interval.usable_for_statistics:
        return "unknown"
    if interval.classification == ActivityClassification.MOVEMENT:
        return "movement"
    if interval.classification == ActivityClassification.STOP:
        return "observed_stop"
    if interval.classification == ActivityClassification.OBSERVATION_GAP:
        return "gap"
    return "unknown"


def _split_at_local_midnight(
    interval: ObservationInterval,
    zone: ZoneInfo,
) -> tuple[_IntervalSlice, ...]:
    start = interval.started_at.astimezone(timezone.utc)
    end = interval.ended_at.astimezone(timezone.utc)
    cursor = start
    allocated = 0.0
    distance_allocated = 0.0
    pieces: list[_IntervalSlice] = []
    category = _category(interval)
    while cursor < end:
        local_date = cursor.astimezone(zone).date()
        next_date = local_date + timedelta(days=1)
        midnight = datetime.combine(next_date, time.min, tzinfo=zone).astimezone(timezone.utc)
        segment_end = min(end, midnight)
        if segment_end <= cursor:
            raise ValueError(f"unable to find next local midnight for {zone.key}")
        is_last = segment_end == end
        duration = (
            interval.elapsed_seconds - allocated
            if is_last
            else (segment_end - cursor).total_seconds()
        )
        distance = (
            interval.geodesic_distance_meters - distance_allocated
            if is_last
            else interval.geodesic_distance_meters
            * duration
            / interval.elapsed_seconds
        )
        allocated += duration
        distance_allocated += distance
        pieces.append(_IntervalSlice(
            interval=interval,
            local_date=local_date,
            started_at=cursor.astimezone(zone),
            ended_at=segment_end.astimezone(zone),
            duration_seconds=duration,
            distance_meters=distance,
            category=category,
        ))
        cursor = segment_end
    return tuple(pieces)


def _source_reference(
    interval: ObservationInterval,
    *,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    duration_seconds: float | None = None,
) -> TemporalSourceReference:
    return TemporalSourceReference(
        driver_id=interval.driver_id,
        start_observation_index=interval.start_observation_index,
        end_observation_index=interval.end_observation_index,
        started_at=started_at or interval.started_at,
        ended_at=ended_at or interval.ended_at,
        duration_seconds=(
            interval.elapsed_seconds if duration_seconds is None else duration_seconds
        ),
        classification=_category(interval),
    )


def _base_events_by_driver(
    events: tuple[AnalyzedEvent, ...],
) -> dict[UUID, tuple[AnalyzedEvent, ...]]:
    grouped: dict[UUID, list[AnalyzedEvent]] = defaultdict(list)
    for event in events:
        if event.event_type in _BASE_EVENT_TYPES:
            grouped[event.driver_id].append(event)
    return {
        driver_id: tuple(sorted(driver_events, key=lambda event: str(event.event_id)))
        for driver_id, driver_events in grouped.items()
    }


def _event_ids_for_intervals(
    intervals: tuple[ObservationInterval, ...] | list[ObservationInterval],
    events_by_driver: dict[UUID, tuple[AnalyzedEvent, ...]],
) -> tuple[UUID, ...]:
    ids: set[UUID] = set()
    for interval in intervals:
        for event in events_by_driver.get(interval.driver_id, ()):
            if any(
                evidence.first_observation.observation_index
                <= interval.end_observation_index
                and evidence.last_observation.observation_index
                >= interval.start_observation_index
                for evidence in event.evidence
            ):
                ids.add(event.event_id)
    return tuple(sorted(ids, key=str))


def _build_trips(
    intervals: tuple[ObservationInterval, ...],
    events_by_driver: dict[UUID, tuple[AnalyzedEvent, ...]],
    zone: ZoneInfo,
    threshold_minutes: int,
) -> list[InferredTrip]:
    trips: list[InferredTrip] = []
    by_driver: dict[UUID, list[ObservationInterval]] = defaultdict(list)
    for interval in intervals:
        by_driver[interval.driver_id].append(interval)
    threshold_seconds = threshold_minutes * 60

    for driver_id in sorted(by_driver, key=str):
        ordered = by_driver[driver_id]
        current: list[ObservationInterval] = []

        def finish_trip() -> None:
            nonlocal current
            if not current or not any(_category(item) == "movement" for item in current):
                current = []
                return
            references = tuple(_source_reference(item) for item in current)
            source_start = min(ref.start_observation_index for ref in references)
            source_end = max(ref.end_observation_index for ref in references)
            local_start_date = current[0].started_at.astimezone(zone).date()
            duration_by_category = _totals(
                (ref.classification, ref.duration_seconds) for ref in references
            )
            movement_intervals = [
                item for item in current if _category(item) == "movement"
            ]
            trips.append(InferredTrip(
                trip_id=_stable_id(
                    driver_id, local_start_date.isoformat(), source_start, source_end, "trip"
                ),
                driver_id=driver_id,
                local_start_date=local_start_date,
                started_at=current[0].started_at,
                ended_at=current[-1].ended_at,
                movement_duration_seconds=duration_by_category["movement"],
                observed_stop_duration_seconds=duration_by_category["observed_stop"],
                observation_gap_duration_seconds=duration_by_category["gap"],
                unknown_duration_seconds=duration_by_category["unknown"],
                movement_distance_meters=sum(
                    item.geodesic_distance_meters for item in movement_intervals
                ),
                interval_count=len(current),
                movement_interval_count=len(movement_intervals),
                observed_stop_interval_count=sum(
                    _category(item) == "observed_stop" for item in current
                ),
                source_references=references,
                event_ids=_event_ids_for_intervals(current, events_by_driver),
            ))
            current = []

        index = 0
        while index < len(ordered):
            interval = ordered[index]
            category = _category(interval)
            if category in {"gap", "unknown"}:
                finish_trip()
                index += 1
                continue
            if category == "observed_stop":
                stop_run = [interval]
                next_index = index + 1
                while next_index < len(ordered):
                    previous = stop_run[-1]
                    candidate = ordered[next_index]
                    if (
                        _category(candidate) != "observed_stop"
                        or previous.end_observation_index
                        != candidate.start_observation_index
                        or previous.ended_at.astimezone(timezone.utc)
                        != candidate.started_at.astimezone(timezone.utc)
                    ):
                        break
                    stop_run.append(candidate)
                    next_index += 1
                if sum(item.elapsed_seconds for item in stop_run) >= threshold_seconds:
                    finish_trip()
                    index = next_index
                    continue
                current.extend(stop_run)
                index = next_index
                continue
            current.append(interval)
            index += 1
        finish_trip()

    return sorted(
        trips,
        key=lambda trip: (
            str(trip.driver_id),
            trip.started_at.astimezone(timezone.utc),
            trip.trip_id.hex,
        ),
    )


def _build_daily_summaries(
    slices: tuple[_IntervalSlice, ...],
    events_by_driver: dict[UUID, tuple[AnalyzedEvent, ...]],
    trips: list[InferredTrip],
) -> list[DailySummary]:
    grouped: dict[tuple[UUID, date], list[_IntervalSlice]] = defaultdict(list)
    for item in slices:
        grouped[(item.interval.driver_id, item.local_date)].append(item)
    result: list[DailySummary] = []
    trips_by_day: dict[tuple[UUID, date], list[UUID]] = defaultdict(list)
    for trip in trips:
        trips_by_day[(trip.driver_id, trip.local_start_date)].append(trip.trip_id)

    for (driver_id, local_date), items in sorted(
        grouped.items(), key=lambda pair: (str(pair[0][0]), pair[0][1])
    ):
        items.sort(key=lambda item: (
            item.started_at.astimezone(timezone.utc),
            item.interval.start_observation_index,
        ))
        references = tuple(
            _source_reference(
                item.interval,
                started_at=item.started_at,
                ended_at=item.ended_at,
                duration_seconds=item.duration_seconds,
            )
            for item in items
        )
        unique_intervals = _unique_intervals(items)
        totals = _totals((item.category, item.duration_seconds) for item in items)
        event_ids = _event_ids_for_intervals(unique_intervals, events_by_driver)
        source_start, source_end = _source_range(unique_intervals)
        result.append(DailySummary(
            summary_id=_stable_id(
                driver_id, local_date.isoformat(), source_start, source_end, "day"
            ),
            driver_id=driver_id,
            local_date=local_date,
            started_at=items[0].started_at,
            ended_at=items[-1].ended_at,
            movement_duration_seconds=totals["movement"],
            observed_stop_duration_seconds=totals["observed_stop"],
            observation_gap_duration_seconds=totals["gap"],
            unknown_duration_seconds=totals["unknown"],
            movement_distance_meters=sum(
                item.distance_meters
                for item in items
                if item.category == "movement"
            ),
            interval_count=len(unique_intervals),
            movement_interval_count=sum(
                _category(item) == "movement" for item in unique_intervals
            ),
            observed_stop_interval_count=sum(
                _category(item) == "observed_stop" for item in unique_intervals
            ),
            observation_gap_interval_count=sum(
                _category(item) == "gap" for item in unique_intervals
            ),
            unknown_interval_count=sum(
                _category(item) == "unknown" for item in unique_intervals
            ),
            event_count=len(event_ids),
            event_ids=event_ids,
            inferred_trip_ids=tuple(sorted(
                trips_by_day[(driver_id, local_date)], key=str
            )),
            source_references=references,
        ))
    return result


def _build_period_summaries(
    intervals: tuple[ObservationInterval, ...],
    slices: tuple[_IntervalSlice, ...],
    events_by_driver: dict[UUID, tuple[AnalyzedEvent, ...]],
    trips: list[InferredTrip],
) -> list[DriverPeriodSummary]:
    intervals_by_driver: dict[UUID, list[ObservationInterval]] = defaultdict(list)
    slices_by_driver: dict[UUID, list[_IntervalSlice]] = defaultdict(list)
    trips_by_driver: dict[UUID, list[InferredTrip]] = defaultdict(list)
    for interval in intervals:
        intervals_by_driver[interval.driver_id].append(interval)
    for item in slices:
        slices_by_driver[item.interval.driver_id].append(item)
    for trip in trips:
        trips_by_driver[trip.driver_id].append(trip)

    result: list[DriverPeriodSummary] = []
    for driver_id in sorted(intervals_by_driver, key=str):
        source_intervals = intervals_by_driver[driver_id]
        source_slices = slices_by_driver[driver_id]
        local_dates = [item.local_date for item in source_slices]
        start_date, end_date = min(local_dates), max(local_dates)
        references = tuple(_source_reference(item) for item in source_intervals)
        totals = _totals(
            (item.category, item.duration_seconds) for item in source_slices
        )
        event_ids = _event_ids_for_intervals(source_intervals, events_by_driver)
        source_start, source_end = _source_range(source_intervals)
        period_trips = trips_by_driver[driver_id]
        result.append(DriverPeriodSummary(
            summary_id=_stable_id(
                driver_id,
                f"{start_date.isoformat()}..{end_date.isoformat()}",
                source_start,
                source_end,
                "period",
            ),
            driver_id=driver_id,
            period_start_date=start_date,
            period_end_date=end_date,
            started_at=min(
                source_intervals, key=lambda item: item.started_at.astimezone(timezone.utc)
            ).started_at,
            ended_at=max(
                source_intervals, key=lambda item: item.ended_at.astimezone(timezone.utc)
            ).ended_at,
            movement_duration_seconds=totals["movement"],
            observed_stop_duration_seconds=totals["observed_stop"],
            observation_gap_duration_seconds=totals["gap"],
            unknown_duration_seconds=totals["unknown"],
            movement_distance_meters=sum(
                item.geodesic_distance_meters
                for item in source_intervals
                if _category(item) == "movement"
            ),
            interval_count=len(source_intervals),
            movement_interval_count=sum(
                _category(item) == "movement" for item in source_intervals
            ),
            observed_stop_interval_count=sum(
                _category(item) == "observed_stop" for item in source_intervals
            ),
            observation_gap_interval_count=sum(
                _category(item) == "gap" for item in source_intervals
            ),
            unknown_interval_count=sum(
                _category(item) == "unknown" for item in source_intervals
            ),
            event_count=len(event_ids),
            event_ids=event_ids,
            inferred_trip_ids=tuple(sorted(
                (trip.trip_id for trip in period_trips), key=str
            )),
            source_references=references,
        ))
    return result


def _unique_intervals(items: list[_IntervalSlice]) -> list[ObservationInterval]:
    unique: dict[tuple[int, int], ObservationInterval] = {}
    for item in items:
        key = (
            item.interval.start_observation_index,
            item.interval.end_observation_index,
        )
        unique[key] = item.interval
    return sorted(
        unique.values(),
        key=lambda item: (
            item.started_at.astimezone(timezone.utc),
            item.start_observation_index,
        ),
    )


def _source_range(
    intervals: list[ObservationInterval],
) -> tuple[int, int]:
    return (
        min(item.start_observation_index for item in intervals),
        max(item.end_observation_index for item in intervals),
    )


def _totals(
    values: Iterable[tuple[_Category, float]],
) -> dict[str, float]:
    totals = {
        "movement": 0.0,
        "observed_stop": 0.0,
        "gap": 0.0,
        "unknown": 0.0,
    }
    for category, seconds in values:
        totals[category] += seconds
    return totals


def _stable_id(
    driver_id: UUID,
    date_range: str,
    source_start: int,
    source_end: int,
    kind: str,
) -> UUID:
    return uuid5(
        _TEMPORAL_NAMESPACE,
        f"{kind}|{driver_id}|{date_range}|{source_start}:{source_end}",
    )
