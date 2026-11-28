from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from typing import Iterable
from uuid import UUID

from .models import GPSObservation, GroundTruthEvent, SimulationStatistics


def calculate_statistics(
    driver_id: UUID,
    route_distance_meters: float,
    elapsed_seconds: float,
    driving_seconds: float,
    break_seconds: float,
    daily_rest_seconds: float,
    weekly_rest_seconds: float,
    short_stop_seconds: float,
    observations: Iterable[GPSObservation],
    events: Iterable[GroundTruthEvent],
    average_driving_speed_kmh: float | None,
    maximum_true_speed_kmh: float,
    suppressed_observations: int,
    extended_driving_day_count: int,
    compliance_violation_count: int,
) -> SimulationStatistics:
    event_list = list(events)
    gps_failures = [event for event in event_list if event.event_type == "GPS_FAILURE"]
    speeding = [event for event in event_list if event.event_type == "SPEEDING"]
    gps_failure_seconds = sum(
        (event.ended_at - event.started_at).total_seconds()
        for event in gps_failures
        if event.ended_at is not None
    )
    speeding_seconds = sum(
        (event.ended_at - event.started_at).total_seconds()
        for event in speeding
        if event.ended_at is not None
    )
    maximum_excess = max(
        (
            float(event.attributes.get("maximum_excess_speed_kmh", 0))
            for event in speeding
        ),
        default=0.0,
    )
    weekly_seconds: dict[str, float] = defaultdict(float)
    for event in event_list:
        if event.event_type != "DRIVING" or event.ended_at is None:
            continue
        cursor = event.started_at.astimezone(timezone.utc)
        end = event.ended_at.astimezone(timezone.utc)
        simulation_timezone = event.started_at.tzinfo
        while cursor < end:
            local_cursor = cursor.astimezone(simulation_timezone)
            week_start = local_cursor.date() - timedelta(
                days=local_cursor.weekday()
            )
            next_week = datetime.combine(
                week_start + timedelta(days=7),
                time.min,
                tzinfo=simulation_timezone,
            ).astimezone(timezone.utc)
            interval_end = min(end, next_week)
            weekly_seconds[local_cursor.strftime("%G-W%V")] += (
                interval_end - cursor
            ).total_seconds()
            cursor = interval_end
    return SimulationStatistics(
        driver_id=driver_id,
        route_distance_meters=route_distance_meters,
        elapsed_seconds=elapsed_seconds,
        total_driving_seconds=driving_seconds,
        total_break_seconds=break_seconds,
        total_daily_rest_seconds=daily_rest_seconds,
        total_weekly_rest_seconds=weekly_rest_seconds,
        total_short_stop_seconds=short_stop_seconds,
        average_driving_speed_kmh=average_driving_speed_kmh,
        maximum_true_speed_kmh=maximum_true_speed_kmh,
        gps_observation_count=sum(1 for _ in observations),
        suppressed_gps_observation_count=suppressed_observations,
        gps_failure_count=len(gps_failures),
        gps_failure_seconds=gps_failure_seconds,
        speeding_event_count=len(speeding),
        speeding_seconds=speeding_seconds,
        maximum_speed_excess_kmh=maximum_excess,
        extended_driving_day_count=extended_driving_day_count,
        driving_seconds_per_calendar_week=dict(weekly_seconds),
        compliance_violation_count=compliance_violation_count,
    )
