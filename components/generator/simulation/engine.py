from __future__ import annotations

import hashlib
import random
from datetime import datetime, time, timedelta, timezone
from uuid import UUID, NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from routing.models import RoadClassification, RouteSnapshot
from routing.snapshots import lookup_route_position
from routing.speed_policy import SimulationSpeedPolicy

from .anomalies import AnomalyScheduler
from .clock import SimulationClock
from .configuration import (
    GenerationConfig,
    effective_config_for_driver,
)
from .driving_profiles import resolve_profile
from .gps_sampler import GPSSampler
from .ground_truth import GroundTruthCollector
from .models import (
    DriverSimulationResult,
    GPSObservation,
    SimulationResult,
    ValidationResult,
)
from .rest_scheduler import RestPolicy, RestScheduler
from .state import ActivityState, SimulationState
from .statistics import calculate_statistics
from .validation import validate_observation_contract, validate_simulation_result
from .vehicle_dynamics import VehicleDynamics


SIMULATION_VERSION = "1.2.0"


def _stable_seed(seed: int, namespace: str) -> int:
    digest = hashlib.sha256(f"{seed}:{namespace}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _synthetic_driver_id(seed: int, index: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"gps-track-rag.synthetic-driver/{seed}/{index}")


class SimulationEngine:
    def __init__(
        self,
        config: GenerationConfig,
        snapshot: RouteSnapshot,
        time_step_seconds: float = 1.0,
    ) -> None:
        if not snapshot.validation.valid:
            raise ValueError("Route snapshot validation is invalid")
        if snapshot.total_distance_meters <= 0:
            raise ValueError("Route snapshot has no distance")
        if time_step_seconds != 1.0:
            raise ValueError(
                "Only the documented 1-second internal simulation step is supported"
            )
        self.config = config
        self.snapshot = snapshot
        self.time_step_seconds = float(time_step_seconds)

    def run(
        self,
        driver_ids: tuple[UUID, ...] | list[UUID] | None = None,
        start_at: datetime | None = None,
    ) -> SimulationResult:
        return self.simulate(driver_ids=driver_ids, start_at=start_at)

    def simulate(
        self,
        driver_ids: tuple[UUID, ...] | list[UUID] | None = None,
        start_at: datetime | None = None,
        progress_callback=None,
        cancellation_check=None,
    ) -> SimulationResult:
        if start_at is not None and start_at.tzinfo is None:
            raise ValueError("Per-driver start timestamp must be timezone-aware")
        if start_at is not None:
            common_start = start_at
        else:
            common_start = self.config.start_at
        if common_start > datetime.now(timezone.utc):
            raise ValueError("Historical simulation start timestamp cannot be in the future")
        common_start = common_start.astimezone(ZoneInfo(self.config.timezone))

        if driver_ids is None:
            ids = tuple(
                _synthetic_driver_id(self.config.random_seed, index)
                for index in range(self.config.driver_count)
            )
        else:
            ids = tuple(driver_ids)
            if len(ids) != self.config.driver_count:
                raise ValueError("driver_ids length must equal configured driver_count")

        generation_run_id = uuid5(
            NAMESPACE_URL,
            (
                f"gps-track-rag/simulation/{SIMULATION_VERSION}/"
                f"{self.snapshot.content_checksum}/{self.config.random_seed}/"
                f"{common_start.isoformat()}"
            ),
        )
        driver_results = []
        for index, driver_id in enumerate(ids):
            if cancellation_check is not None and cancellation_check():
                raise InterruptedError("Generation cancelled")
            driver_result = self._simulate_driver(index, driver_id, common_start, generation_run_id)
            driver_results.append(driver_result)
            if progress_callback is not None:
                progress_callback(index + 1, len(ids), driver_result)
        driver_results = tuple(driver_results)
        validation = validate_simulation_result(
            self.config,
            self.snapshot,
            driver_results,
        )
        latest = max(
            (result.end_at for result in driver_results),
            default=common_start,
        )
        return SimulationResult(
            simulation_version=SIMULATION_VERSION,
            route_snapshot_checksum=self.snapshot.content_checksum,
            configuration_reference={
                "target_test_id": str(self.config.target_test_id),
                "generation_mode": self.config.generation_mode,
                "timezone": self.config.timezone,
            },
            seed=self.config.random_seed,
            start_at=common_start,
            end_at=latest,
            completion_status=(
                "COMPLETED"
                if all(result.completed for result in driver_results)
                else "PARTIAL"
            ),
            drivers=driver_results,
            aggregate_statistics={
                "driver_count": len(driver_results),
                "gps_observation_count": sum(
                    result.statistics.gps_observation_count
                    for result in driver_results
                ),
                "ground_truth_event_count": sum(
                    len(result.ground_truth_events)
                    for result in driver_results
                ),
            },
            validation=validation,
        )

    def _simulate_driver(
        self,
        index: int,
        driver_id: UUID,
        start_at: datetime,
        generation_run_id: UUID,
    ) -> DriverSimulationResult:
        effective = effective_config_for_driver(self.config, index)
        profile_name = effective.driving_profile
        if profile_name == "MIXED":
            resolved_profile_name = ("CALM", "MODERATE", "AGGRESSIVE")[index % 3]
        else:
            resolved_profile_name = profile_name
        profile = resolve_profile(profile_name, index, effective.custom_profile)

        if resolved_profile_name == "CUSTOM":
            target_speed_low_ratio = profile.target_low_ratio
        else:
            target_speed_low_ratio = profile.target_low_ratio

        speed_seed = _stable_seed(effective.random_seed, f"speed:{driver_id}")
        speed_rng = random.Random(speed_seed)
        rest_seed = _stable_seed(effective.random_seed, f"rest:{driver_id}")
        rest_rng = random.Random(rest_seed)
        anomaly_seed = _stable_seed(effective.random_seed, f"anomalies:{driver_id}")
        anomalies = AnomalyScheduler(
            anomaly_seed,
            effective.gps_failures.frequency_per_driving_hour,
            effective.gps_failures.duration_seconds_min,
            effective.gps_failures.duration_seconds_max,
            (
                effective.custom_profile.speeding_frequency_per_driving_hour
                if effective.driving_profile == "CUSTOM"
                and effective.custom_profile is not None
                and effective.custom_profile.speeding_frequency_per_driving_hour
                is not None
                else effective.speeding.frequency_per_driving_hour
            ),
            effective.speeding.duration_seconds_min,
            effective.speeding.duration_seconds_max,
            effective.speeding.magnitude_kmh,
        )
        sampler_seed = _stable_seed(effective.random_seed, f"gps:{driver_id}")
        sampler = GPSSampler(
            driver_id,
            effective.gps_sampling_interval_seconds,
            effective.positioning_error.horizontal_error_meters,
            effective.positioning_error.include_stationary_variation,
            sampler_seed,
        )
        rest_policy = RestPolicy(
            max_continuous_driving_minutes=effective.driving_rest_policy.max_continuous_driving_minutes,
            minimum_break_minutes=effective.driving_rest_policy.minimum_break_minutes,
            split_break_15_plus_30_minutes=effective.driving_rest_policy.split_break_15_plus_30_minutes,
            standard_daily_driving_minutes=effective.driving_rest_policy.standard_daily_driving_minutes,
            extended_daily_driving_minutes=effective.driving_rest_policy.extended_daily_driving_minutes,
            max_extended_days_per_week=effective.driving_rest_policy.max_extended_days_per_week,
            weekly_driving_minutes=effective.driving_rest_policy.weekly_driving_minutes,
            two_week_driving_minutes=effective.driving_rest_policy.two_week_driving_minutes,
            regular_daily_rest_minutes=effective.driving_rest_policy.regular_daily_rest_minutes,
            split_daily_rest_180_plus_540_minutes=effective.driving_rest_policy.split_daily_rest_180_plus_540_minutes,
            regular_weekly_rest_minutes=effective.driving_rest_policy.regular_weekly_rest_minutes,
            allow_reduced_weekly_rest=effective.driving_rest_policy.allow_reduced_weekly_rest,
        )
        rest_scheduler = RestScheduler(rest_policy)
        dynamics = VehicleDynamics(
            profile.acceleration_mps2,
            profile.deceleration_mps2,
        )
        speed_policy = SimulationSpeedPolicy(
            motorway_kmh=effective.speed_limits.motorway_kmh,
            divided_road_kmh=effective.speed_limits.divided_road_kmh,
            other_road_kmh=effective.speed_limits.other_road_kmh,
            urban_kmh=effective.speed_limits.urban_kmh,
        )
        state = SimulationState(activity=ActivityState.DRIVING)
        simulation_timezone = ZoneInfo(effective.timezone)
        clock = SimulationClock(
            start_at.astimezone(simulation_timezone),
            self.time_step_seconds,
        )
        collector = GroundTruthCollector(driver_id, generation_run_id)
        observations: list[GPSObservation] = []
        collector.add("TRIP_START", clock.current_at, attributes={"route_snapshot_checksum": self.snapshot.content_checksum})

        rest_remaining = 0.0
        rest_kind: ActivityState | None = None
        rest_started_at: datetime | None = None
        next_short_stop_elapsed = rest_rng.uniform(5400.0, 9000.0)
        driving_event_start: datetime | None = clock.current_at
        gps_failure_event_start: datetime | None = None
        driving_seconds = 0.0
        break_seconds = 0.0
        daily_rest_seconds = 0.0
        weekly_rest_seconds = 0.0
        short_stop_seconds = 0.0
        suppressed_observations = 0
        maximum_true_speed = 0.0
        weighted_speed_kmh_km = 0.0
        extended_periods_by_week: dict[str, int] = {}
        extended_period_count = 0
        compliance_violations = 0
        daily_period_start_at = clock.current_at
        weekly_period_start_at = clock.current_at
        daily_period_week = daily_period_start_at.strftime("%G-W%V")
        daily_period_extended = (
            effective.driving_rest_policy.max_extended_days_per_week > 0
        )
        daily_period_extension_used = False
        current_week_start = (
            clock.current_at.date()
            - timedelta(days=clock.current_at.weekday())
        )
        previous_week_driving_seconds = 0.0
        city_active = False
        city_entry_start: datetime | None = None
        total_traveled = 0.0
        road_segment_cursor = 0
        previous_route_position = 0.0
        finish_type = effective.finish_condition.type

        if finish_type == "TOTAL_DISTANCE_METERS":
            finish_distance = effective.finish_condition.total_distance_meters or self.snapshot.total_distance_meters
        elif finish_type == "END_TIME":
            finish_distance = float("inf")
        else:
            finish_distance = self.snapshot.total_distance_meters

        end_limit = (
            effective.finish_condition.end_at
            if effective.finish_condition.type == "END_TIME"
            else None
        )
        max_steps = 60 * 60 * 24 * 365 * 5

        for _ in range(max_steps):
            if end_limit is not None and clock.current_at >= end_limit:
                break
            if total_traveled >= finish_distance:
                break

            local_day = clock.current_at.date()
            week_start = local_day - timedelta(days=local_day.weekday())
            if week_start != current_week_start:
                previous_week_driving_seconds = state.weekly_driving_seconds
                state.weekly_driving_seconds = 0.0
                current_week_start = week_start

            daily_limit_minutes = (
                effective.driving_rest_policy.extended_daily_driving_minutes
                if daily_period_extended
                else effective.driving_rest_policy.standard_daily_driving_minutes
            )
            weekly_limit_reached = rest_scheduler.needs_weekly_rest(
                state.weekly_driving_seconds
            )
            two_week_limit_reached = rest_scheduler.needs_two_week_rest(
                state.weekly_driving_seconds,
                previous_week_driving_seconds,
            )
            weekly_rest_duration = timedelta(
                minutes=effective.driving_rest_policy.regular_weekly_rest_minutes
            )
            weekly_completion_deadline = (
                weekly_period_start_at.astimezone(timezone.utc)
                + timedelta(days=7)
            )
            latest_weekly_rest_start = (
                weekly_completion_deadline - weekly_rest_duration
            )
            weekly_deadline_due = (
                clock.current_at.astimezone(timezone.utc)
                >= latest_weekly_rest_start
                - timedelta(
                    minutes=(
                        effective.driving_rest_policy.regular_daily_rest_minutes
                        + effective.driving_rest_policy.minimum_break_minutes
                        + 15
                    )
                )
            )

            if state.activity == ActivityState.DRIVING:
                if (
                    weekly_deadline_due
                    or weekly_limit_reached
                    or two_week_limit_reached
                ):
                    if driving_event_start is not None:
                        collector.add("DRIVING", driving_event_start, clock.current_at)
                        driving_event_start = None
                    state.activity = ActivityState.WEEKLY_REST
                    rest_kind = ActivityState.WEEKLY_REST
                    if weekly_limit_reached or two_week_limit_reached:
                        next_week_start = current_week_start + timedelta(days=7)
                        next_week_boundary = datetime.combine(
                            next_week_start,
                            time.min,
                            tzinfo=simulation_timezone,
                        ).astimezone(timezone.utc)
                        seconds_until_week_boundary = (
                            next_week_boundary
                            - clock.current_at.astimezone(timezone.utc)
                        ).total_seconds()
                        rest_remaining = max(
                            rest_policy.regular_weekly_rest_minutes * 60,
                            seconds_until_week_boundary,
                        )
                    else:
                        rest_remaining = rest_policy.regular_weekly_rest_minutes * 60
                    rest_started_at = clock.current_at
                elif rest_scheduler.needs_continuous_break(state.continuous_driving_seconds):
                    if driving_event_start is not None:
                        collector.add("DRIVING", driving_event_start, clock.current_at)
                        driving_event_start = None
                    state.activity = ActivityState.BREAK
                    rest_kind = ActivityState.BREAK
                    rest_remaining = rest_policy.minimum_break_minutes * 60
                    rest_started_at = clock.current_at
                elif rest_scheduler.needs_daily_rest(
                    state.daily_driving_seconds,
                    daily_limit_minutes,
                ) or clock.current_at.astimezone(timezone.utc) >= (
                    daily_period_start_at.astimezone(timezone.utc)
                    + timedelta(hours=24)
                    - timedelta(
                        minutes=effective.driving_rest_policy.regular_daily_rest_minutes
                    )
                ):
                    if driving_event_start is not None:
                        collector.add("DRIVING", driving_event_start, clock.current_at)
                        driving_event_start = None
                    state.activity = ActivityState.DAILY_REST
                    rest_kind = ActivityState.DAILY_REST
                    rest_remaining = rest_policy.regular_daily_rest_minutes * 60
                    rest_started_at = clock.current_at
                elif clock.elapsed_seconds >= next_short_stop_elapsed:
                    if driving_event_start is not None:
                        collector.add("DRIVING", driving_event_start, clock.current_at)
                        driving_event_start = None
                    state.activity = ActivityState.SHORT_STOP
                    rest_kind = ActivityState.SHORT_STOP
                    rest_remaining = rest_rng.uniform(300.0, 900.0)
                    rest_started_at = clock.current_at

            if state.activity in (
                ActivityState.BREAK,
                ActivityState.DAILY_REST,
                ActivityState.WEEKLY_REST,
                ActivityState.SHORT_STOP,
            ):
                state.vehicle_speed_mps = 0.0
                rest_remaining -= self.time_step_seconds
                if state.activity == ActivityState.BREAK:
                    break_seconds += self.time_step_seconds
                elif state.activity == ActivityState.DAILY_REST:
                    daily_rest_seconds += self.time_step_seconds
                elif state.activity == ActivityState.WEEKLY_REST:
                    weekly_rest_seconds += self.time_step_seconds
                else:
                    short_stop_seconds += self.time_step_seconds
                if rest_remaining <= 0:
                    if rest_kind == ActivityState.BREAK:
                        state.continuous_driving_seconds = 0.0
                    elif rest_kind == ActivityState.DAILY_REST:
                        state.continuous_driving_seconds = 0.0
                        state.daily_driving_seconds = 0.0
                    elif rest_kind == ActivityState.WEEKLY_REST:
                        state.continuous_driving_seconds = 0.0
                        state.daily_driving_seconds = 0.0
                    rest_end_at = clock.current_at + timedelta(
                        seconds=self.time_step_seconds
                    )
                    if rest_kind in (
                        ActivityState.DAILY_REST,
                        ActivityState.WEEKLY_REST,
                    ):
                        daily_period_start_at = rest_end_at
                        daily_period_week = daily_period_start_at.strftime("%G-W%V")
                        daily_period_extended = (
                            extended_periods_by_week.get(daily_period_week, 0)
                            < effective.driving_rest_policy.max_extended_days_per_week
                        )
                        daily_period_extension_used = False
                    if rest_kind == ActivityState.WEEKLY_REST:
                        weekly_period_start_at = rest_end_at
                    if rest_kind == ActivityState.SHORT_STOP:
                        next_short_stop_elapsed = (
                            clock.elapsed_seconds
                            + self.time_step_seconds
                            + rest_rng.uniform(5400.0, 9000.0)
                        )
                        collector.add(
                            "SHORT_STOP",
                            rest_started_at or clock.current_at,
                            rest_end_at,
                            location_quality="SIMULATED",
                            duration_seconds=(
                                rest_end_at - (rest_started_at or clock.current_at)
                            ).total_seconds(),
                        )
                    else:
                        collector.add(
                            rest_kind.value,
                            rest_started_at or clock.current_at,
                            rest_end_at,
                        )
                    state.activity = ActivityState.DRIVING
                    rest_kind = None
                    rest_started_at = None
                    driving_event_start = rest_end_at
                anomalies.step(self.time_step_seconds, False, clock.current_at)
            else:
                position_distance = (
                    min(total_traveled, self.snapshot.total_distance_meters)
                    if finish_type == "END_OF_ROUTE"
                    else (
                        total_traveled % self.snapshot.total_distance_meters
                        if finish_type in ("END_TIME", "TOTAL_DISTANCE_METERS")
                        else total_traveled
                    )
                )
                position = lookup_route_position(self.snapshot, position_distance)
                if position_distance < previous_route_position:
                    road_segment_cursor = 0
                previous_route_position = position_distance
                segment = None
                while (
                    road_segment_cursor < len(self.snapshot.road_segments)
                    and position_distance
                    > self.snapshot.road_segments[road_segment_cursor].end_distance_meters
                ):
                    road_segment_cursor += 1
                if road_segment_cursor < len(self.snapshot.road_segments):
                    candidate = self.snapshot.road_segments[road_segment_cursor]
                    if candidate.start_distance_meters <= position_distance <= candidate.end_distance_meters:
                        segment = candidate
                if segment is not None:
                    road_class = segment.normalized_class
                    explicit_limit = segment.attributes.get("explicit_speed_limit_kmh")
                    limit = speed_policy.defaults[road_class]
                    if explicit_limit is not None and explicit_limit.value is not None:
                        limit = min(limit, float(explicit_limit.value))
                    limit_source = (
                        explicit_limit.provenance.source.value
                        if explicit_limit is not None
                        else "SIMULATION_DEFAULT"
                    )
                    if road_class == RoadClassification.URBAN:
                        if not city_active:
                            city_active = True
                            city_entry_start = clock.current_at
                            collector.add(
                                "CITY_ENTRY",
                                clock.current_at,
                                attributes={"classification": "URBAN", "inferred": True},
                            )
                    elif city_active:
                        city_active = False
                        collector.add("CITY_EXIT", clock.current_at, attributes={"classification": "URBAN", "inferred": True})
                else:
                    road_class = RoadClassification.UNKNOWN
                    limit = effective.speed_limits.other_road_kmh
                    limit_source = "SIMULATION_DEFAULT"

                speed_active_before = anomalies.speed_active
                gps_failed, speeding = anomalies.step(
                    self.time_step_seconds,
                    True,
                    clock.current_at,
                )
                if speed_active_before is not None and anomalies.speed_active is None:
                    excess = max(
                        0.0,
                        speed_active_before.maximum_true_speed_kmh
                        - speed_active_before.maximum_limit_kmh,
                    )
                    if excess > 0:
                        collector.add(
                            "SPEEDING",
                            speed_active_before.started_at or start_at,
                            clock.current_at,
                            model_speed_limit_kmh=speed_active_before.maximum_limit_kmh,
                            maximum_observed_true_speed_kmh=speed_active_before.maximum_true_speed_kmh,
                            average_true_speed_kmh=speed_active_before.average_true_speed_kmh,
                            maximum_excess_speed_kmh=excess,
                            road_classification="VARIED",
                            attribute_provenance="SNAPSHOT/PROVENANCE",
                        )
                if gps_failed and gps_failure_event_start is None:
                    gps_failure_event_start = clock.current_at
                elif not gps_failed and gps_failure_event_start is not None:
                    collector.add(
                        "GPS_FAILURE",
                        gps_failure_event_start,
                        clock.current_at,
                        duration_seconds=(
                            clock.current_at - gps_failure_event_start
                        ).total_seconds(),
                    )
                    gps_failure_event_start = None

                if speeding and anomalies.speed_active is not None:
                    target_limit = limit + anomalies.speed_active.magnitude_kmh
                else:
                    target_limit = limit

                if effective.driving_profile == "CUSTOM":
                    custom_target = effective.custom_profile.target_speed_kmh if effective.custom_profile else None
                    if speeding:
                        target_limit = limit + anomalies.speed_active.magnitude_kmh
                    elif custom_target is not None:
                        variability = (
                            effective.custom_profile.speed_variability_kmh or 0.0
                            if effective.custom_profile is not None
                            else 0.0
                        )
                        varied_target = float(custom_target) + speed_rng.uniform(
                            -variability,
                            variability,
                        )
                        target_limit = min(max(0.0, varied_target), limit)
                    else:
                        target_ratio = profile.target_low_ratio
                        target_limit = limit * target_ratio
                else:
                    target_ratio = speed_rng.uniform(profile.target_low_ratio, profile.target_high_ratio)
                    if speeding:
                        target_limit = limit + anomalies.speed_active.magnitude_kmh
                    else:
                        target_limit = limit * target_ratio
                target_speed_mps = target_limit / 3.6
                new_speed, distance = dynamics.step(
                    state.vehicle_speed_mps,
                    target_speed_mps,
                    self.time_step_seconds,
                )
                state.vehicle_speed_mps = new_speed
                distance = min(distance, finish_distance - total_traveled)
                distance = min(distance, self.snapshot.total_distance_meters - (total_traveled % self.snapshot.total_distance_meters))
                if distance < 0:
                    distance = 0.0
                total_traveled += distance
                state.route_distance_meters = total_traveled

                true_speed_kmh = new_speed * 3.6
                maximum_true_speed = max(maximum_true_speed, true_speed_kmh)
                weighted_speed_kmh_km += true_speed_kmh * (distance / 1000.0)
                driving_seconds += self.time_step_seconds
                state.continuous_driving_seconds += self.time_step_seconds
                state.daily_driving_seconds += self.time_step_seconds
                state.weekly_driving_seconds += self.time_step_seconds

                if (
                    daily_period_extended
                    and not daily_period_extension_used
                    and state.daily_driving_seconds > (
                    effective.driving_rest_policy.standard_daily_driving_minutes
                    * 60
                    )
                ):
                    extended_periods_by_week[daily_period_week] = (
                        extended_periods_by_week.get(daily_period_week, 0) + 1
                    )
                    extended_period_count += 1
                    daily_period_extension_used = True

                if anomalies.speed_active is not None:
                    active = anomalies.speed_active
                    active.maximum_true_speed_kmh = max(
                        active.maximum_true_speed_kmh,
                        true_speed_kmh,
                    )
                    active.speed_samples += 1
                    active.average_true_speed_kmh = (
                        active.average_true_speed_kmh * (active.speed_samples - 1)
                        + true_speed_kmh
                    ) / active.speed_samples
                    active.maximum_limit_kmh = max(active.maximum_limit_kmh, limit)

            if sampler.due(clock.elapsed_seconds):
                if anomalies.gps_active is not None:
                    suppressed_observations += 1
                else:
                    route_position = (
                        min(total_traveled, self.snapshot.total_distance_meters)
                        if finish_type == "END_OF_ROUTE"
                        else total_traveled % self.snapshot.total_distance_meters
                    )
                    observations.append(
                        sampler.sample(
                            self.snapshot,
                            route_position,
                            clock.current_at,
                            state.activity == ActivityState.DRIVING
                            and state.vehicle_speed_mps > 0,
                        )
                    )
                sampler.mark_sampled(clock.elapsed_seconds)

            if total_traveled >= finish_distance:
                if (
                    total_traveled <= self.snapshot.total_distance_meters
                    and anomalies.gps_active is None
                ):
                    route_position = min(total_traveled, self.snapshot.total_distance_meters)
                    if not observations or observations[-1].recorded_at != clock.current_at:
                        observations.append(
                            sampler.sample(
                                self.snapshot,
                                route_position,
                                clock.current_at,
                                False,
                            )
                        )
                break

            clock.advance(self.time_step_seconds)

        if driving_event_start is not None:
            collector.add("DRIVING", driving_event_start, clock.current_at)
        if gps_failure_event_start is not None:
            collector.add(
                "GPS_FAILURE",
                gps_failure_event_start,
                clock.current_at,
                duration_seconds=(clock.current_at - gps_failure_event_start).total_seconds(),
            )

        if anomalies.speed_active is not None:
            active = anomalies.speed_active
            excess = max(
                0.0,
                active.maximum_true_speed_kmh - active.maximum_limit_kmh,
            )
            if excess > 0:
                collector.add(
                    "SPEEDING",
                    active.started_at or start_at,
                    clock.current_at,
                    model_speed_limit_kmh=active.maximum_limit_kmh,
                    maximum_observed_true_speed_kmh=active.maximum_true_speed_kmh,
                    average_true_speed_kmh=active.average_true_speed_kmh,
                    maximum_excess_speed_kmh=excess,
                    road_classification="VARIED",
                    attribute_provenance="SNAPSHOT/PROVENANCE",
                )

        collector.add(
            "TRIP_END",
            clock.current_at,
            attributes={
                "completion_status": (
                    "COMPLETED"
                    if total_traveled >= finish_distance
                    else "PARTIAL"
                ),
                "true_route_distance_meters": total_traveled,
            },
        )
        if clock.current_at > datetime.now(timezone.utc):
            raise ValueError("Generated observations would extend beyond the historical current time")

        observation_tuple = tuple(observations)
        event_tuple = tuple(collector.events)
        average_speed = (
            sum(
                0.0
                for _ in ()
            )
            or None
        )
        if driving_seconds > 0:
            average_speed = weighted_speed_kmh_km / max(
                0.001,
                total_traveled / 1000.0,
            )

        statistics = calculate_statistics(
            driver_id=driver_id,
            route_distance_meters=min(total_traveled, self.snapshot.total_distance_meters),
            elapsed_seconds=clock.elapsed_seconds,
            driving_seconds=driving_seconds,
            break_seconds=break_seconds,
            daily_rest_seconds=daily_rest_seconds,
            weekly_rest_seconds=weekly_rest_seconds,
            short_stop_seconds=short_stop_seconds,
            observations=observation_tuple,
            events=event_tuple,
            average_driving_speed_kmh=average_speed,
            maximum_true_speed_kmh=maximum_true_speed,
            suppressed_observations=suppressed_observations,
            extended_driving_day_count=extended_period_count,
            compliance_violation_count=compliance_violations,
        )
        completed = total_traveled >= finish_distance
        result = DriverSimulationResult(
            driver_id=driver_id,
            profile=resolved_profile_name,
            start_at=start_at,
            end_at=clock.current_at,
            completed=completed,
            observations=observation_tuple,
            ground_truth_events=event_tuple,
            statistics=statistics,
            validation=ValidationResult(valid=True),
        )
        result = result.model_copy(
            update={"validation": validate_observation_contract(result)}
        )
        return result


def run_simulation(
    config: GenerationConfig,
    snapshot: RouteSnapshot,
    driver_ids: tuple[UUID, ...] | list[UUID] | None = None,
    time_step_seconds: float = 1.0,
) -> SimulationResult:
    return SimulationEngine(config, snapshot, time_step_seconds).simulate(driver_ids)


def run_multiple_simulations(
    config: GenerationConfig,
    snapshot: RouteSnapshot,
    driver_ids: tuple[UUID, ...] | list[UUID] | None = None,
    time_step_seconds: float = 1.0,
) -> SimulationResult:
    return run_simulation(config, snapshot, driver_ids, time_step_seconds)
