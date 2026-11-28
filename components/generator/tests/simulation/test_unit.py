from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
import json
import jsonschema

from components.shared.driver_identity import assign_synthetic_names
from routing.models import (
    RoadClassification,
    RouteGeometryPoint,
    RouteLeg,
    RouteSnapshot,
    RouteValidationResult,
    RoutingProviderMetadata,
    TruckRoutingConfig,
    Waypoint,
)
from routing.snapshots import calculate_snapshot_checksum
from simulation.configuration import effective_config_for_driver, load_generation_config
from simulation.engine import SimulationEngine
from simulation.export import export_observations_csv
from simulation.models import GroundTruthEvent
from routing.snapshots import load_snapshot
from simulation.models import DriverSimulationResult, SimulationStatistics, ValidationResult
from simulation.validation import validate_simulation_result
from simulation.rest_scheduler import RestPolicy, RestScheduler
from simulation.statistics import calculate_statistics
from simulation.vehicle_dynamics import VehicleDynamics


def make_snapshot(distance: float = 2800.0) -> RouteSnapshot:
    geometry = (
        RouteGeometryPoint(latitude=51.0, longitude=71.0),
        RouteGeometryPoint(latitude=51.02, longitude=71.02),
    )
    snapshot = RouteSnapshot(
        snapshot_id=uuid4(),
        route_name="simulation-test",
        waypoints=(
            Waypoint(name="A", latitude=51.0, longitude=71.0),
            Waypoint(name="B", latitude=51.02, longitude=71.02),
        ),
        truck_config=TruckRoutingConfig(),
        provider=RoutingProviderMetadata(
            name="TEST",
            version="1",
            map_dataset_identity="test",
            map_dataset_checksum="test",
        ),
        geometry=geometry,
        legs=(RouteLeg(
            leg_id="leg-1",
            start_waypoint_index=0,
            end_waypoint_index=1,
            geometry_index_start=0,
            geometry_index_end=1,
            start_distance_meters=0,
            end_distance_meters=distance,
        ),),
        road_segments=(),
        cumulative_distances_meters=(0.0, distance),
        total_distance_meters=distance,
        created_at=datetime.now(timezone.utc),
        validation=RouteValidationResult(valid=True),
    )
    return snapshot.model_copy(update={"content_checksum": calculate_snapshot_checksum(snapshot)})


def make_config() -> object:
    config = load_generation_config(
        Path(__file__).resolve().parents[4] / "contracts" / "examples" / "baseline.json"
    )
    payload = config.model_dump(mode="python")
    payload.update({
        "driver_count": 1,
        "gps_sampling_interval_seconds": 60,
        "positioning_error": {"horizontal_error_meters": 5, "include_stationary_variation": True},
        "gps_failures": {"frequency_per_driving_hour": 0, "duration_seconds_min": 0, "duration_seconds_max": 0},
        "speeding": {"frequency_per_driving_hour": 0, "duration_seconds_min": 300, "duration_seconds_max": 300, "magnitude_kmh": 0},
    })
    return type(config).model_validate(payload)


def make_ground_truth_event(
    event_type: str,
    driver_id,
    run_id,
    started_at: datetime,
    duration_seconds: int,
) -> GroundTruthEvent:
    return GroundTruthEvent(
        id=uuid4(),
        generation_run_id=run_id,
        driver_id=driver_id,
        event_type=event_type,
        started_at=started_at,
        ended_at=started_at + timedelta(seconds=duration_seconds),
        attributes={"source": "independent-generator-ground-truth"},
    )


def make_validation_driver(
    events: tuple[GroundTruthEvent, ...],
    started_at: datetime,
    ended_at: datetime,
) -> DriverSimulationResult:
    driver_id = events[0].driver_id
    driving_seconds = sum(
        (event.ended_at - event.started_at).total_seconds()
        for event in events
        if event.event_type == "DRIVING" and event.ended_at is not None
    )
    return DriverSimulationResult(
        driver_id=driver_id,
        profile="MODERATE",
        start_at=started_at,
        end_at=ended_at,
        completed=True,
        observations=(),
        ground_truth_events=events,
        statistics=SimulationStatistics(
            driver_id=driver_id,
            route_distance_meters=2800,
            elapsed_seconds=(ended_at - started_at).total_seconds(),
            total_driving_seconds=driving_seconds,
        ),
        validation=ValidationResult(valid=True),
    )


def test_vehicle_accelerates_smoothly():
    dynamics = VehicleDynamics(acceleration_mps2=0.5, deceleration_mps2=1.0)
    speed, distance = dynamics.step(0.0, 20.0, 1.0)
    assert 0 < speed <= 0.5
    assert distance > 0


def test_vehicle_decelerates_and_stationary():
    dynamics = VehicleDynamics(acceleration_mps2=0.5, deceleration_mps2=1.0)
    speed, distance = dynamics.step(10.0, 0.0, 1.0)
    assert speed == 9.0
    assert distance > 0
    stationary, stationary_distance = dynamics.step(0.0, 0.0, 1.0)
    assert stationary == 0
    assert stationary_distance == 0


def test_rest_scheduler_boundaries():
    scheduler = RestScheduler(RestPolicy())
    assert scheduler.needs_continuous_break(270 * 60)
    assert scheduler.is_full_break(45 * 60)
    assert not scheduler.is_valid_split_break(15 * 60, 30 * 60)
    assert not scheduler.is_valid_split_break(14 * 60, 31 * 60)
    assert scheduler.is_valid_daily_rest(660 * 60)
    assert not scheduler.is_valid_split_daily_rest(180 * 60, 540 * 60)
    assert scheduler.is_valid_weekly_rest(2700 * 60)
    assert scheduler.needs_weekly_rest(3360 * 60)
    assert scheduler.needs_two_week_rest(2040 * 60, 3360 * 60)
    assert not scheduler.needs_two_week_rest(2000 * 60, 3360 * 60)


def test_disabled_reduced_weekly_rest():
    with pytest.raises(ValueError):
        RestScheduler(RestPolicy(allow_reduced_weekly_rest=True))


def test_per_driver_profile_overrides_are_effective():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["driver_count"] = 2
    payload["driver_overrides"] = (
        {"driver_index": 0, "driving_profile": "CALM"},
        {"driver_index": 1, "driving_profile": "AGGRESSIVE"},
    )
    config = type(config).model_validate(payload)

    assert effective_config_for_driver(config, 0).driving_profile == "CALM"
    assert effective_config_for_driver(config, 1).driving_profile == "AGGRESSIVE"


def test_random_profile_probabilities_are_weighted_and_must_total_100():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["profile_assignment"] = {
        "mode": "RANDOM",
        "probabilities_percent": {
            "calm": 30,
            "moderate": 50,
            "aggressive": 20,
        },
    }
    payload["driver_count"] = 3
    payload["driver_overrides"] = tuple(
        {"driver_index": index, "driving_profile": profile}
        for index, profile in enumerate(("CALM", "MODERATE", "AGGRESSIVE"))
    )
    random_config = type(config).model_validate(payload)
    assert random_config.profile_assignment.probabilities_percent.moderate == 50
    actual_profiles = tuple(
        driver.profile
        for driver in SimulationEngine(random_config, make_snapshot()).simulate().drivers
    )
    assert actual_profiles == ("CALM", "MODERATE", "AGGRESSIVE")

    payload["profile_assignment"]["probabilities_percent"]["aggressive"] = 19
    with pytest.raises(Exception, match="must total 100 percent"):
        type(config).model_validate(payload)


def test_custom_profile_parameters_are_effective_in_simulation():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["driving_profile"] = "CUSTOM"
    payload["custom_profile"] = {
        "target_speed_kmh": 20,
        "acceleration_mps2": 0.2,
        "deceleration_mps2": 0.6,
        "speed_variability_kmh": 0,
        "speeding_frequency_per_driving_hour": 0,
    }
    custom_config = type(config).model_validate(payload)
    result = SimulationEngine(custom_config, make_snapshot(2800)).simulate()
    assert result.drivers[0].completed
    assert result.drivers[0].statistics.maximum_true_speed_kmh <= 20


def test_end_of_route_does_not_restart_at_route_start():
    config = make_config()
    snapshot = make_snapshot()
    result = SimulationEngine(config, snapshot).simulate()
    observations = result.drivers[0].observations

    assert observations
    assert abs(observations[-1].latitude - 51.02) < 0.001
    assert abs(observations[-1].longitude - 71.02) < 0.001
    for previous, following in zip(observations, observations[1:]):
        assert following.recorded_at > previous.recorded_at


def test_short_simulation_reproducible_and_csv(tmp_path):
    config = make_config()
    snapshot = make_snapshot()
    first = SimulationEngine(config, snapshot, 1.0).simulate()
    assign_synthetic_names([driver.driver_id for driver in first.drivers])
    second = SimulationEngine(config, snapshot, 1.0).simulate()
    assert first.drivers[0].observations == second.drivers[0].observations
    assert first.drivers[0].ground_truth_events == second.drivers[0].ground_truth_events
    assert first.drivers[0].completed

    path = export_observations_csv(first.drivers[0].observations, tmp_path / "observations.csv")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "driver_id,recorded_at,latitude,longitude"


def test_only_one_second_internal_step_is_supported():
    config = make_config()
    snapshot = make_snapshot()
    with pytest.raises(ValueError, match="1-second"):
        SimulationEngine(config, snapshot, 10.0)


def test_split_and_reduced_rest_configuration_is_rejected():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["driving_rest_policy"]["split_break_15_plus_30_minutes"] = True
    with pytest.raises(Exception):
        type(config).model_validate(payload)

    payload = config.model_dump(mode="python")
    payload["driving_rest_policy"]["allow_reduced_weekly_rest"] = True
    with pytest.raises(Exception):
        type(config).model_validate(payload)


def test_ground_truth_accepts_short_stop():
    event = GroundTruthEvent(
        id=uuid4(),
        generation_run_id=uuid4(),
        driver_id=uuid4(),
        event_type="SHORT_STOP",
        started_at=datetime.now(timezone.utc),
        ended_at=datetime.now(timezone.utc),
        attributes={"location_quality": "SIMULATED"},
    )
    assert event.event_type == "SHORT_STOP"


def test_baseline_enriched_snapshot_never_exceeds_moderate_policy():
    config = make_config()
    snapshot = load_snapshot(
        Path(__file__).resolve().parents[4] / "docs" / "exports" / "short-enriched.json"
    )
    result = SimulationEngine(config, snapshot, 1.0).simulate()
    assert result.drivers[0].completed
    assert result.drivers[0].statistics.maximum_true_speed_kmh <= 90.0


def test_sampling_intervals_preserve_motion_and_ground_truth():
    config = make_config()
    snapshot = make_snapshot(28000.0)
    results = []
    for interval in (10, 30, 60):
        payload = config.model_dump(mode="python")
        payload["gps_sampling_interval_seconds"] = interval
        effective = type(config).model_validate(payload)
        results.append(SimulationEngine(effective, snapshot, 1.0).simulate().drivers[0])
    for result in results:
        assert result.statistics.maximum_true_speed_kmh == results[0].statistics.maximum_true_speed_kmh
        assert result.statistics.elapsed_seconds == results[0].statistics.elapsed_seconds
        assert result.statistics.route_distance_meters == results[0].statistics.route_distance_meters
        assert result.ground_truth_events == results[0].ground_truth_events


def test_real_snapshot_sampling_intervals_preserve_complete_ground_truth():
    config = make_config()
    snapshot = load_snapshot(
        Path(__file__).resolve().parents[4] / "docs" / "exports" / "short-enriched.json"
    )
    results = []
    for interval in (10, 30, 60):
        payload = config.model_dump(mode="python")
        payload["gps_sampling_interval_seconds"] = interval
        payload["gps_failures"]["frequency_per_driving_hour"] = 0
        payload["speeding"]["frequency_per_driving_hour"] = 0
        effective = type(config).model_validate(payload)
        results.append(SimulationEngine(effective, snapshot, 1.0).simulate().drivers[0])
    for result in results:
        assert result.statistics.elapsed_seconds == results[0].statistics.elapsed_seconds
        assert result.statistics.route_distance_meters == results[0].statistics.route_distance_meters
        assert result.statistics.maximum_true_speed_kmh == results[0].statistics.maximum_true_speed_kmh
        assert result.end_at == results[0].end_at
        assert result.ground_truth_events == results[0].ground_truth_events


def test_five_driver_northern_job_completes_with_calendar_daily_limits():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload.update({
        "start_at": datetime(2026, 1, 4, 19, tzinfo=timezone.utc),
        "timezone": "Asia/Almaty",
        "driver_count": 5,
        "gps_sampling_interval_seconds": 60,
        "route": {"type": "PREDEFINED", "route_id": "northern", "waypoints": ()},
        "driving_profile": "MODERATE",
        "random_seed": 20260105,
        "generation_mode": "REPLACE",
        "driver_overrides": (),
    })
    payload["gps_failures"] = {
        "frequency_per_driving_hour": 0,
        "duration_seconds_min": 300,
        "duration_seconds_max": 900,
    }
    payload["speeding"] = {
        "frequency_per_driving_hour": 0,
        "duration_seconds_min": 300,
        "duration_seconds_max": 900,
        "magnitude_kmh": 10,
    }
    effective_config = type(config).model_validate(payload)
    snapshot = load_snapshot(
        Path(__file__).resolve().parents[4] / "docs" / "exports" / "northern.json"
    )

    result = SimulationEngine(effective_config, snapshot).simulate()

    assert result.completion_status == "COMPLETED"
    assert len(result.drivers) == 5
    assert all(driver.completed for driver in result.drivers)
    assert result.validation.valid, result.validation.issues
    assert all(driver.statistics.extended_driving_day_count <= 2 for driver in result.drivers)


def test_daily_driving_counter_does_not_reset_at_local_midnight():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    started_at = datetime(2026, 1, 5, 19, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    events = []
    cursor = started_at
    for drive_minutes in (270, 270, 61):
        events.append(make_ground_truth_event(
            "DRIVING", driver_id, run_id, cursor, drive_minutes * 60
        ))
        cursor += timedelta(minutes=drive_minutes)
        if drive_minutes != 61:
            events.append(make_ground_truth_event(
                "BREAK", driver_id, run_id, cursor, 45 * 60
            ))
            cursor += timedelta(minutes=45)
    result = make_validation_driver(tuple(events), started_at, cursor)

    validation = validate_simulation_result(config, snapshot, (result,))

    assert not validation.valid
    assert any(issue.code == "DAILY_DRIVING_LIMIT" for issue in validation.issues)


def test_two_daily_periods_may_drive_on_same_local_date_when_rest_qualifies():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    started_at = datetime(2026, 1, 5, 0, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    events = []
    cursor = started_at

    for drive_minutes in (270, 230):
        events.append(make_ground_truth_event(
            "DRIVING", driver_id, run_id, cursor, drive_minutes * 60
        ))
        cursor += timedelta(minutes=drive_minutes)
        if drive_minutes == 270:
            events.append(make_ground_truth_event(
                "BREAK", driver_id, run_id, cursor, 45 * 60
            ))
            cursor += timedelta(minutes=45)
    events.append(make_ground_truth_event(
        "DAILY_REST", driver_id, run_id, cursor, 660 * 60
    ))
    cursor += timedelta(minutes=660)
    second_period_start = cursor
    events.append(make_ground_truth_event(
        "DRIVING", driver_id, run_id, cursor, 270 * 60
    ))
    cursor += timedelta(minutes=270)
    events.append(make_ground_truth_event(
        "BREAK", driver_id, run_id, cursor, 45 * 60
    ))
    cursor += timedelta(minutes=45)
    events.append(make_ground_truth_event(
        "DRIVING", driver_id, run_id, cursor, 30 * 60
    ))
    cursor += timedelta(minutes=30)
    result = make_validation_driver(tuple(events), started_at, cursor)

    validation = validate_simulation_result(config, snapshot, (result,))
    driving_on_first_date = sum(
        (event.ended_at - event.started_at).total_seconds()
        for event in events
        if event.event_type == "DRIVING"
        and event.started_at.date() == started_at.date()
    )

    assert second_period_start.date() == started_at.date()
    assert driving_on_first_date > 600 * 60
    assert validation.valid, validation.issues


def test_daily_driving_period_over_limit_is_rejected():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    started_at = datetime(2026, 1, 5, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    events = []
    cursor = started_at
    for drive_minutes in (270, 270, 61):
        events.append(make_ground_truth_event(
            "DRIVING", driver_id, run_id, cursor, drive_minutes * 60
        ))
        cursor += timedelta(minutes=drive_minutes)
        if drive_minutes != 61:
            events.append(make_ground_truth_event(
                "BREAK", driver_id, run_id, cursor, 45 * 60
            ))
            cursor += timedelta(minutes=45)
    result = make_validation_driver(tuple(events), started_at, cursor)

    validation = validate_simulation_result(config, snapshot, (result,))

    assert not validation.valid
    assert any(issue.code == "DAILY_DRIVING_LIMIT" for issue in validation.issues)


def test_daily_rest_resets_counter_and_may_complete_same_calendar_date():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    started_at = datetime(2026, 1, 5, 0, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    events = []
    cursor = started_at
    for drive_minutes in (270, 230):
        events.append(make_ground_truth_event(
            "DRIVING", driver_id, run_id, cursor, drive_minutes * 60
        ))
        cursor += timedelta(minutes=drive_minutes)
        if drive_minutes == 270:
            events.append(make_ground_truth_event(
                "BREAK", driver_id, run_id, cursor, 45 * 60
            ))
            cursor += timedelta(minutes=45)
    rest = make_ground_truth_event(
        "DAILY_REST", driver_id, run_id, cursor, 660 * 60
    )
    events.append(rest)
    cursor = rest.ended_at
    events.append(make_ground_truth_event(
        "DRIVING", driver_id, run_id, cursor, 270 * 60
    ))
    cursor += timedelta(minutes=270)
    events.append(make_ground_truth_event(
        "BREAK", driver_id, run_id, cursor, 45 * 60
    ))
    cursor += timedelta(minutes=45)
    events.append(make_ground_truth_event(
        "DRIVING", driver_id, run_id, cursor, 30 * 60
    ))
    cursor += timedelta(minutes=30)
    result = make_validation_driver(tuple(events), started_at, cursor)

    validation = validate_simulation_result(config, snapshot, (result,))

    assert rest.started_at.date() == started_at.date()
    assert rest.ended_at.date() == started_at.date()
    assert validation.valid, validation.issues


def test_extended_period_is_assigned_to_week_of_start_when_crossing_monday():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["driving_rest_policy"]["max_extended_days_per_week"] = 1
    config = type(config).model_validate(payload)
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    driver_id = uuid4()
    run_id = uuid4()
    cursor = datetime(2026, 1, 11, 14, tzinfo=timezone_info)
    events = []
    for period_index in range(2):
        for drive_minutes in (270, 270, 30):
            events.append(make_ground_truth_event(
                "DRIVING", driver_id, run_id, cursor, drive_minutes * 60
            ))
            cursor += timedelta(minutes=drive_minutes)
            if drive_minutes != 30:
                events.append(make_ground_truth_event(
                    "BREAK", driver_id, run_id, cursor, 45 * 60
                ))
                cursor += timedelta(minutes=45)
        if period_index == 0:
            events.append(make_ground_truth_event(
                "DAILY_REST", driver_id, run_id, cursor, 660 * 60
            ))
            cursor += timedelta(minutes=660)
    result = make_validation_driver(
        tuple(events),
        datetime(2026, 1, 11, 14, tzinfo=timezone_info),
        cursor,
    )

    validation = validate_simulation_result(config, snapshot, (result,))

    assert validation.valid, validation.issues


def test_weekly_statistics_split_driving_at_local_monday():
    timezone_info = ZoneInfo("Asia/Almaty")
    driver_id = uuid4()
    event = make_ground_truth_event(
        "DRIVING",
        driver_id,
        uuid4(),
        datetime(2026, 1, 11, 23, tzinfo=timezone_info),
        2 * 60 * 60,
    )
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["driving_rest_policy"]["weekly_driving_minutes"] = 75
    config = type(config).model_validate(payload)
    result = make_validation_driver(
        (event,),
        event.started_at,
        event.ended_at,
    )
    validation = validate_simulation_result(config, make_snapshot(), (result,))

    statistics = calculate_statistics(
        driver_id=driver_id,
        route_distance_meters=2800,
        elapsed_seconds=2 * 60 * 60,
        driving_seconds=2 * 60 * 60,
        break_seconds=0,
        daily_rest_seconds=0,
        weekly_rest_seconds=0,
        short_stop_seconds=0,
        observations=(),
        events=(event,),
        average_driving_speed_kmh=60,
        maximum_true_speed_kmh=60,
        suppressed_observations=0,
        extended_driving_day_count=0,
        compliance_violation_count=0,
    )

    assert statistics.driving_seconds_per_calendar_week == {
        "2026-W02": 3600,
        "2026-W03": 3600,
    }
    assert validation.valid, validation.issues


def test_simulation_schedules_daily_rest_by_24_hour_deadline():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload.update({
        "start_at": datetime(2026, 1, 5, 0, tzinfo=timezone.utc),
        "driving_profile": "CUSTOM",
        "custom_profile": {
            "target_speed_kmh": 1,
            "acceleration_mps2": 0.5,
            "deceleration_mps2": 0.8,
            "speed_variability_kmh": 0,
            "speeding_frequency_per_driving_hour": 0,
        },
    })
    payload["driving_rest_policy"]["standard_daily_driving_minutes"] = 2000
    payload["driving_rest_policy"]["extended_daily_driving_minutes"] = 3000
    payload["driving_rest_policy"]["weekly_driving_minutes"] = 10000
    payload["driving_rest_policy"]["two_week_driving_minutes"] = 20000
    config = type(config).model_validate(payload)
    result = SimulationEngine(config, make_snapshot(30_000)).simulate()
    daily_rests = [
        event
        for event in result.drivers[0].ground_truth_events
        if event.event_type == "DAILY_REST"
    ]

    assert daily_rests
    deadline = result.drivers[0].start_at + timedelta(hours=24)
    assert daily_rests[0].started_at.astimezone(timezone.utc) <= (
        deadline - timedelta(minutes=config.driving_rest_policy.regular_daily_rest_minutes)
    )
    assert daily_rests[0].ended_at.astimezone(timezone.utc) <= deadline
    assert daily_rests[0].ended_at - daily_rests[0].started_at == timedelta(
        minutes=config.driving_rest_policy.regular_daily_rest_minutes
    )


def test_simulation_daily_counter_resets_only_after_qualifying_rest():
    config = make_config()
    payload = config.model_dump(mode="python")
    payload["start_at"] = datetime(2026, 1, 5, 14, tzinfo=timezone.utc)
    config = type(config).model_validate(payload)
    result = SimulationEngine(config, make_snapshot(2_000_000)).simulate()
    events = result.drivers[0].ground_truth_events
    first_daily_rest = next(
        event for event in events if event.event_type == "DAILY_REST"
    )
    driving_before_first_rest = sum(
        (event.ended_at - event.started_at).total_seconds()
        for event in events
        if event.event_type == "DRIVING"
        and event.ended_at is not None
        and event.ended_at <= first_daily_rest.started_at
    )

    assert result.validation.valid, result.validation.issues
    assert first_daily_rest.started_at.date() > result.drivers[0].start_at.date()
    assert driving_before_first_rest == 600 * 60


def test_independent_validator_rejects_missed_daily_rest_deadline():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    started_at = datetime(2026, 1, 5, 0, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    driving = make_ground_truth_event(
        "DRIVING", driver_id, run_id, started_at, 60 * 60
    )
    rest_start = started_at + timedelta(hours=13, minutes=1)
    rest = make_ground_truth_event(
        "DAILY_REST", driver_id, run_id, rest_start, 660 * 60
    )
    result = make_validation_driver(
        (driving, rest),
        started_at,
        rest.ended_at,
    )

    validation = validate_simulation_result(config, snapshot, (result,))

    assert not validation.valid
    assert any(issue.code == "DAILY_REST_DEADLINE" for issue in validation.issues)


def test_weekly_rest_completes_daily_rest_after_its_minimum_duration():
    config = make_config()
    started_at = datetime(2026, 1, 5, 0, tzinfo=ZoneInfo(config.timezone))
    driver_id = uuid4()
    run_id = uuid4()
    weekly_rest = make_ground_truth_event(
        "WEEKLY_REST",
        driver_id,
        run_id,
        started_at + timedelta(hours=12),
        config.driving_rest_policy.regular_weekly_rest_minutes * 60,
    )
    result = make_validation_driver(
        (weekly_rest,),
        started_at,
        weekly_rest.ended_at,
    )

    validation = validate_simulation_result(config, make_snapshot(), (result,))

    assert validation.valid, validation.issues


def test_terminal_horizon_before_daily_rest_deadline_is_incomplete_not_invalid():
    config = make_config()
    started_at = datetime(2026, 1, 5, 0, tzinfo=ZoneInfo(config.timezone))
    driver_id = uuid4()
    run_id = uuid4()
    driving = make_ground_truth_event(
        "DRIVING", driver_id, run_id, started_at, 60 * 60
    )
    terminal_at = started_at + timedelta(hours=23, minutes=59)
    result = make_validation_driver((driving,), started_at, terminal_at)

    validation = validate_simulation_result(config, make_snapshot(), (result,))

    assert validation.valid, validation.issues


def test_independent_validator_rejects_weekly_rest_completed_after_deadline():
    config = make_config()
    started_at = datetime(2026, 1, 5, 0, tzinfo=ZoneInfo(config.timezone))
    driver_id = uuid4()
    run_id = uuid4()
    weekly_rest = make_ground_truth_event(
        "WEEKLY_REST",
        driver_id,
        run_id,
        started_at + timedelta(days=6),
        config.driving_rest_policy.regular_weekly_rest_minutes * 60,
    )
    result = make_validation_driver(
        (weekly_rest,),
        started_at,
        weekly_rest.ended_at,
    )

    validation = validate_simulation_result(config, make_snapshot(), (result,))

    assert not validation.valid
    assert any(issue.code == "WEEKLY_REST_DEADLINE" for issue in validation.issues)


def test_independent_validator_rejects_third_extended_day_in_a_week():
    config = make_config()
    snapshot = make_snapshot()
    timezone_info = ZoneInfo(config.timezone)
    monday = datetime(2026, 1, 5, 0, tzinfo=timezone_info)
    driver_id = uuid4()
    run_id = uuid4()
    events = []
    cursor = monday
    for period_index in range(3):
        for duration_minutes in (240, 240, 90):
            events.append(make_ground_truth_event(
                "DRIVING", driver_id, run_id, cursor, duration_minutes * 60
            ))
            cursor += timedelta(minutes=duration_minutes)
            if duration_minutes != 90:
                events.append(make_ground_truth_event(
                    "BREAK", driver_id, run_id, cursor, 45 * 60
                ))
                cursor += timedelta(minutes=45)
        if period_index < 2:
            events.append(make_ground_truth_event(
                "DAILY_REST", driver_id, run_id, cursor, 660 * 60
            ))
            cursor += timedelta(minutes=660)
    result = make_validation_driver(tuple(events), monday, cursor)

    validation = validate_simulation_result(config, snapshot, (result,))

    assert not validation.valid
    assert any(
        issue.code == "EXTENDED_DAILY_DRIVING_LIMIT"
        for issue in validation.issues
    )


def test_independent_validator_detects_invalid_continuous_driving():
    config = make_config()
    snapshot = make_snapshot()
    now = datetime.now(timezone.utc)
    invalid_event = GroundTruthEvent(
        id=uuid4(),
        generation_run_id=uuid4(),
        driver_id=uuid4(),
        event_type="DRIVING",
        started_at=now,
        ended_at=now,
        attributes={"source": "independent-generator-ground-truth"},
    )
    invalid_event = invalid_event.model_copy(update={
        "ended_at": now + timedelta(minutes=271),
    })
    statistics = SimulationStatistics(
        driver_id=invalid_event.driver_id,
        route_distance_meters=2800,
        elapsed_seconds=16260,
        total_driving_seconds=16260,
    )
    result = DriverSimulationResult(
        driver_id=invalid_event.driver_id,
        profile="MODERATE",
        start_at=now,
        end_at=now + timedelta(minutes=271),
        completed=True,
        observations=(),
        ground_truth_events=(invalid_event,),
        statistics=statistics,
        validation=ValidationResult(valid=True),
    )
    validation = validate_simulation_result(config, snapshot, (result,))
    assert not validation.valid
    assert any(issue.code == "CONTINUOUS_DRIVING_LIMIT" for issue in validation.issues)


def test_independent_validator_does_not_reset_continuous_counter_at_short_stop():
    config = make_config()
    snapshot = make_snapshot()
    started_at = datetime(2026, 1, 5, tzinfo=timezone.utc)
    driver_id = uuid4()
    run_id = uuid4()
    events = (
        make_ground_truth_event("DRIVING", driver_id, run_id, started_at, 180 * 60),
        make_ground_truth_event(
            "SHORT_STOP", driver_id, run_id,
            started_at + timedelta(minutes=180), 10 * 60,
        ),
        make_ground_truth_event(
            "DRIVING", driver_id, run_id,
            started_at + timedelta(minutes=190), 100 * 60,
        ),
    )
    result = make_validation_driver(
        events,
        started_at,
        events[-1].ended_at,
    )

    validation = validate_simulation_result(config, snapshot, (result,))

    assert not validation.valid
    assert any(issue.code == "CONTINUOUS_DRIVING_LIMIT" for issue in validation.issues)


def test_independent_validator_resets_continuous_counter_after_qualifying_break():
    config = make_config()
    snapshot = make_snapshot()
    started_at = datetime(2026, 1, 5, tzinfo=timezone.utc)
    driver_id = uuid4()
    run_id = uuid4()
    first_drive = make_ground_truth_event(
        "DRIVING", driver_id, run_id, started_at, 270 * 60
    )
    break_event = make_ground_truth_event(
        "BREAK", driver_id, run_id, first_drive.ended_at, 45 * 60
    )
    second_drive = make_ground_truth_event(
        "DRIVING", driver_id, run_id, break_event.ended_at, 270 * 60
    )
    result = make_validation_driver(
        (first_drive, break_event, second_drive),
        started_at,
        second_drive.ended_at,
    )

    validation = validate_simulation_result(config, snapshot, (result,))

    assert validation.valid, validation.issues


def test_short_stop_ground_truth_matches_formal_schema():
    schema_path = Path(__file__).resolve().parents[4] / "contracts" / "schemas" / "ground-truth-event.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    event = {
        "id": str(uuid4()),
        "generation_run_id": str(uuid4()),
        "dataset_revision": 1,
        "driver_id": str(uuid4()),
        "event_type": "SHORT_STOP",
        "started_at": now.isoformat(),
        "ended_at": (now + timedelta(minutes=10)).isoformat(),
        "attributes": {
            "source": "independent-generator-ground-truth",
            "location_quality": "SIMULATED",
        },
    }
    jsonschema.validate(event, schema)
