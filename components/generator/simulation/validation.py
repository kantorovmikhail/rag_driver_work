from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from routing.models import RouteSnapshot

from .configuration import GenerationConfig
from .models import DriverSimulationResult, GroundTruthEvent, ValidationIssue, ValidationResult


def _calendar_week_driving_totals(
    driving_events: list[GroundTruthEvent],
    simulation_timezone: ZoneInfo,
) -> dict[date, float]:
    weekly_seconds: dict[date, float] = {}
    for event in driving_events:
        if event.ended_at is None:
            continue
        cursor = event.started_at.astimezone(timezone.utc)
        end = event.ended_at.astimezone(timezone.utc)
        while cursor < end:
            local_cursor = cursor.astimezone(simulation_timezone)
            day = local_cursor.date()
            next_midnight = datetime.combine(
                day + timedelta(days=1),
                time.min,
                tzinfo=simulation_timezone,
            ).astimezone(timezone.utc)
            interval_end = min(end, next_midnight)
            duration = (interval_end - cursor).total_seconds()
            week_start = day - timedelta(days=day.weekday())
            weekly_seconds[week_start] = weekly_seconds.get(week_start, 0.0) + duration
            cursor = interval_end
    return weekly_seconds


def _daily_driving_periods(
    result: DriverSimulationResult,
) -> list[tuple[datetime, datetime, float]]:
    period_start = result.start_at
    driving_seconds = 0.0
    periods: list[tuple[datetime, datetime, float]] = []
    for event in sorted(
        result.ground_truth_events,
        key=lambda item: (item.started_at, item.event_type),
    ):
        if event.ended_at is None:
            continue
        if event.event_type == "DRIVING":
            driving_seconds += (event.ended_at - event.started_at).total_seconds()
        elif event.event_type in ("DAILY_REST", "WEEKLY_REST"):
            minimum_rest = (
                660 * 60 if event.event_type == "DAILY_REST" else 2700 * 60
            )
            if (event.ended_at - event.started_at).total_seconds() < minimum_rest:
                continue
            periods.append((period_start, event.started_at, driving_seconds))
            period_start = event.ended_at
            driving_seconds = 0.0
    periods.append((period_start, result.end_at, driving_seconds))
    return periods


def _continuous_driving_periods(
    result: DriverSimulationResult,
    config: GenerationConfig,
) -> list[tuple[datetime, datetime, float]]:
    policy = config.driving_rest_policy
    events = sorted(
        result.ground_truth_events,
        key=lambda item: (item.started_at, item.event_type),
    )
    periods: list[tuple[datetime, datetime, float]] = []
    period_start: datetime | None = None
    period_end: datetime | None = None
    driving_seconds = 0.0
    qualifying_rests = {
        "DAILY_REST": policy.regular_daily_rest_minutes * 60,
        "WEEKLY_REST": policy.regular_weekly_rest_minutes * 60,
        "BREAK": policy.minimum_break_minutes * 60,
    }

    for event in events:
        if event.event_type == "DRIVING" and event.ended_at is not None:
            if period_start is None:
                period_start = event.started_at
            period_end = event.ended_at
            driving_seconds += (event.ended_at - event.started_at).total_seconds()
        elif (
            event.event_type in qualifying_rests
            and event.ended_at is not None
            and (event.ended_at - event.started_at).total_seconds()
            >= qualifying_rests[event.event_type]
        ):
            if period_start is not None and period_end is not None:
                periods.append((period_start, period_end, driving_seconds))
            period_start = None
            period_end = None
            driving_seconds = 0.0

    if period_start is not None and period_end is not None:
        periods.append((period_start, period_end, driving_seconds))
    return periods


def _daily_rest_deadline_issues(
    result: DriverSimulationResult,
    config: GenerationConfig,
) -> list[ValidationIssue]:
    daily_rest_seconds = config.driving_rest_policy.regular_daily_rest_minutes * 60
    deadline = timedelta(hours=24)
    period_start = result.start_at.astimezone(timezone.utc)
    issues: list[ValidationIssue] = []
    rests = sorted(
        (
            event for event in result.ground_truth_events
            if event.event_type in ("DAILY_REST", "WEEKLY_REST")
            and event.ended_at is not None
            and (event.ended_at - event.started_at).total_seconds()
            >= (
                daily_rest_seconds
                if event.event_type == "DAILY_REST"
                else config.driving_rest_policy.regular_weekly_rest_minutes * 60
            )
        ),
        key=lambda event: event.started_at,
    )
    for rest in rests:
        rest_start = rest.started_at.astimezone(timezone.utc)
        rest_end = rest.ended_at.astimezone(timezone.utc)
        if rest_start < period_start:
            issues.append(ValidationIssue(
                code="OVERLAPPING_QUALIFYING_RESTS",
                message="Qualifying daily/weekly rest events overlap or are out of sequence",
                severity="ERROR",
                driver_id=result.driver_id,
                violated_rule="REST_EVENT_ORDER",
                started_at=rest.started_at,
                ended_at=rest_end,
            ))
            continue
        daily_rest_completed_at = rest_start + timedelta(
            seconds=daily_rest_seconds
        )
        if daily_rest_completed_at > period_start + deadline:
            elapsed = (daily_rest_completed_at - period_start).total_seconds()
            issues.append(ValidationIssue(
                code="DAILY_REST_DEADLINE",
                message="A qualifying daily or weekly rest was not completed within 24 hours of the daily-period start",
                severity="ERROR",
                driver_id=result.driver_id,
                violated_rule="DAILY_REST_COMPLETION_DEADLINE",
                started_at=period_start,
                ended_at=daily_rest_completed_at,
                actual_duration_seconds=elapsed,
                allowed_duration_seconds=deadline.total_seconds(),
            ))
        period_start = rest_end

    simulation_end = result.end_at.astimezone(timezone.utc)
    if simulation_end >= period_start + deadline:
        elapsed = (simulation_end - period_start).total_seconds()
        issues.append(ValidationIssue(
            code="DAILY_REST_DEADLINE",
            message="The simulation horizon reached the 24-hour rest-completion deadline without a qualifying rest",
            severity="ERROR",
            driver_id=result.driver_id,
            violated_rule="DAILY_REST_COMPLETION_DEADLINE",
            started_at=period_start,
            ended_at=simulation_end,
            actual_duration_seconds=elapsed,
            allowed_duration_seconds=deadline.total_seconds(),
        ))
    return issues


def _weekly_rest_deadline_issues(
    result: DriverSimulationResult,
    config: GenerationConfig,
) -> list[ValidationIssue]:
    deadline = timedelta(days=7)
    minimum_rest = config.driving_rest_policy.regular_weekly_rest_minutes * 60
    period_start = result.start_at.astimezone(timezone.utc)
    issues: list[ValidationIssue] = []
    rests = sorted(
        (
            event for event in result.ground_truth_events
            if event.event_type == "WEEKLY_REST"
            and event.ended_at is not None
            and (event.ended_at - event.started_at).total_seconds() >= minimum_rest
        ),
        key=lambda event: event.started_at,
    )
    for rest in rests:
        rest_end = rest.ended_at.astimezone(timezone.utc)
        if rest.started_at.astimezone(timezone.utc) < period_start:
            issues.append(ValidationIssue(
                code="OVERLAPPING_WEEKLY_RESTS",
                message="Qualifying weekly rest events overlap or are out of sequence",
                severity="ERROR",
                driver_id=result.driver_id,
                violated_rule="WEEKLY_REST_EVENT_ORDER",
                started_at=rest.started_at,
                ended_at=rest_end,
            ))
            continue
        if rest_end > period_start + deadline:
            issues.append(ValidationIssue(
                code="WEEKLY_REST_DEADLINE",
                message="A qualifying weekly rest was not completed within seven elapsed days of the weekly-period start",
                severity="ERROR",
                driver_id=result.driver_id,
                violated_rule="WEEKLY_REST_COMPLETION_DEADLINE",
                started_at=period_start,
                ended_at=rest_end,
                actual_duration_seconds=(rest_end - period_start).total_seconds(),
                allowed_duration_seconds=deadline.total_seconds(),
            ))
        period_start = rest_end

    simulation_end = result.end_at.astimezone(timezone.utc)
    if simulation_end >= period_start + deadline:
        issues.append(ValidationIssue(
            code="WEEKLY_REST_DEADLINE",
            message="The simulation horizon reached the seven-day weekly-rest deadline without a qualifying weekly rest",
            severity="ERROR",
            driver_id=result.driver_id,
            violated_rule="WEEKLY_REST_COMPLETION_DEADLINE",
            started_at=period_start,
            ended_at=simulation_end,
            actual_duration_seconds=(simulation_end - period_start).total_seconds(),
            allowed_duration_seconds=deadline.total_seconds(),
        ))
    return issues


def validate_observation_contract(
    result: DriverSimulationResult,
) -> ValidationResult:
    issues: list[ValidationIssue] = []
    observations = list(result.observations)
    for index, observation in enumerate(observations):
        if not (-90 <= observation.latitude <= 90):
            issues.append(ValidationIssue(
                code="INVALID_LATITUDE",
                message="GPS observation latitude is outside WGS84 range",
                severity="ERROR",
            ))
        if not (-180 <= observation.longitude <= 180):
            issues.append(ValidationIssue(
                code="INVALID_LONGITUDE",
                message="GPS observation longitude is outside WGS84 range",
                severity="ERROR",
            ))
        if index > 0:
            previous = observations[index - 1]
            if observation.recorded_at <= previous.recorded_at:
                issues.append(ValidationIssue(
                    code="NON_MONOTONIC_OBSERVATION_TIME",
                    message="GPS observation timestamps must be strictly increasing",
                    severity="ERROR",
                ))
            if observation.recorded_at - previous.recorded_at > timedelta(days=365):
                issues.append(ValidationIssue(
                    code="LARGE_OBSERVATION_GAP",
                    message="GPS observation gap exceeds one year",
                    severity="WARNING",
                ))
    unique_keys = {(item.driver_id, item.recorded_at) for item in observations}
    if len(unique_keys) != len(observations):
        issues.append(ValidationIssue(
            code="DUPLICATE_OBSERVATION",
            message="Duplicate driver/timestamp observations were generated",
            severity="ERROR",
        ))
    for event in result.ground_truth_events:
        if event.ended_at is not None and event.ended_at < event.started_at:
            issues.append(ValidationIssue(
                code="INVALID_EVENT_DURATION",
                message=f"{event.event_type} ends before it starts",
                severity="ERROR",
            ))
    valid = not any(issue.severity == "ERROR" for issue in issues)
    return ValidationResult(valid=valid, issues=tuple(issues))


def validate_simulation_result(
    config: GenerationConfig,
    snapshot: RouteSnapshot,
    driver_results: tuple[DriverSimulationResult, ...],
) -> ValidationResult:
    issues: list[ValidationIssue] = []
    simulation_timezone = ZoneInfo(config.timezone)
    for result in driver_results:
        events = list(result.ground_truth_events)
        driving_events = [event for event in events if event.event_type == "DRIVING"]
        issues.extend(_daily_rest_deadline_issues(result, config))
        issues.extend(_weekly_rest_deadline_issues(result, config))

        for event in driving_events:
            if event.ended_at is None:
                issues.append(ValidationIssue(
                    code="UNBOUNDED_DRIVING_EVENT",
                    message="Driving event has no end timestamp",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="CONTINUOUS_DRIVING",
                    started_at=event.started_at,
                ))
        for period_start, period_end, duration in _continuous_driving_periods(
            result,
            config,
        ):
            if duration > config.driving_rest_policy.max_continuous_driving_minutes * 60:
                issues.append(ValidationIssue(
                    code="CONTINUOUS_DRIVING_LIMIT",
                    message="Driving accumulated between qualifying breaks exceeded the configured limit",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="CONTINUOUS_DRIVING",
                    started_at=period_start,
                    ended_at=period_end,
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=config.driving_rest_policy.max_continuous_driving_minutes * 60,
                ))

        for event in events:
            if event.event_type not in ("BREAK", "DAILY_REST", "WEEKLY_REST"):
                continue
            if event.ended_at is None:
                continue
            duration = (event.ended_at - event.started_at).total_seconds()
            if event.event_type == "BREAK" and duration < config.driving_rest_policy.minimum_break_minutes * 60:
                issues.append(ValidationIssue(
                    code="QUALIFYING_BREAK_DURATION",
                    message="Break is shorter than the configured minimum",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="QUALIFYING_BREAK",
                    started_at=event.started_at,
                    ended_at=event.ended_at,
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=config.driving_rest_policy.minimum_break_minutes * 60,
                ))
            if event.event_type == "DAILY_REST" and duration < config.driving_rest_policy.regular_daily_rest_minutes * 60:
                issues.append(ValidationIssue(
                    code="DAILY_REST_DURATION",
                    message="Daily rest is shorter than the configured minimum",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="DAILY_REST",
                    started_at=event.started_at,
                    ended_at=event.ended_at,
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=config.driving_rest_policy.regular_daily_rest_minutes * 60,
                ))
            if event.event_type == "WEEKLY_REST" and duration < config.driving_rest_policy.regular_weekly_rest_minutes * 60:
                issues.append(ValidationIssue(
                    code="WEEKLY_REST_DURATION",
                    message="Weekly rest is shorter than the configured minimum",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="WEEKLY_REST",
                    started_at=event.started_at,
                    ended_at=event.ended_at,
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=config.driving_rest_policy.regular_weekly_rest_minutes * 60,
                ))

        weekly_seconds = _calendar_week_driving_totals(
            driving_events,
            simulation_timezone,
        )
        for week_start, duration in weekly_seconds.items():
            allowed = config.driving_rest_policy.weekly_driving_minutes * 60
            if duration > allowed:
                iso_year, iso_week, _ = week_start.isocalendar()
                issues.append(ValidationIssue(
                    code="WEEKLY_DRIVING_LIMIT",
                    message=f"Calendar week {iso_year}-W{iso_week:02d} exceeded the weekly driving limit",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="WEEKLY_DRIVING",
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=allowed,
                ))

        ordered_weeks = sorted(weekly_seconds)
        allowed_two_week = config.driving_rest_policy.two_week_driving_minutes * 60
        for index in range(len(ordered_weeks) - 1):
            first_week = ordered_weeks[index]
            second_week = ordered_weeks[index + 1]
            if second_week != first_week + timedelta(days=7):
                continue
            first = weekly_seconds[first_week]
            second = weekly_seconds[second_week]
            if first + second > allowed_two_week:
                issues.append(ValidationIssue(
                    code="CONSECUTIVE_TWO_WEEK_DRIVING_LIMIT",
                    message="Two consecutive calendar weeks exceeded the driving limit",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="TWO_WEEK_DRIVING",
                    actual_duration_seconds=first + second,
                    allowed_duration_seconds=allowed_two_week,
                ))

        standard_daily_limit = (
            config.driving_rest_policy.standard_daily_driving_minutes * 60
        )
        extended_daily_limit = (
            config.driving_rest_policy.extended_daily_driving_minutes * 60
        )
        extended_periods_by_week: dict[date, int] = {}
        for period_start, period_end, duration in _daily_driving_periods(result):
            week_start = period_start.astimezone(simulation_timezone).date()
            week_start -= timedelta(days=week_start.weekday())
            if duration > standard_daily_limit:
                extended_periods_by_week[week_start] = (
                    extended_periods_by_week.get(week_start, 0) + 1
                )
            if duration > extended_daily_limit:
                issues.append(ValidationIssue(
                    code="DAILY_DRIVING_LIMIT",
                    message="Driving between qualifying daily rests exceeded the extended daily limit",
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="DAILY_DRIVING",
                    actual_duration_seconds=duration,
                    allowed_duration_seconds=extended_daily_limit,
                    started_at=period_start,
                    ended_at=period_end,
                ))
        for week_start, extended_period_count in extended_periods_by_week.items():
            allowed_extended_periods = (
                config.driving_rest_policy.max_extended_days_per_week
            )
            if extended_period_count > allowed_extended_periods:
                issues.append(ValidationIssue(
                    code="EXTENDED_DAILY_DRIVING_LIMIT",
                    message=(
                        f"Calendar week {week_start.isocalendar().year}-"
                        f"W{week_start.isocalendar().week:02d} exceeded the "
                        "maximum number of extended daily driving periods"
                    ),
                    severity="ERROR",
                    driver_id=result.driver_id,
                    violated_rule="MAX_EXTENDED_DAYS_PER_WEEK",
                    actual_duration_seconds=extended_period_count,
                    allowed_duration_seconds=allowed_extended_periods,
                ))

        for event in events:
            if event.event_type == "SPEEDING":
                if event.ended_at is None:
                    continue
                excess = float(event.attributes.get("maximum_excess_speed_kmh", 0.0))
                if excess <= 0:
                    issues.append(ValidationIssue(
                        code="INVALID_SPEEDING_EVENT",
                        message="A SPEEDING event does not describe actual excess speed",
                        severity="ERROR",
                        driver_id=result.driver_id,
                        violated_rule="ACTUAL_SPEEDING",
                        started_at=event.started_at,
                        ended_at=event.ended_at,
                        actual_duration_seconds=(event.ended_at - event.started_at).total_seconds(),
                        allowed_duration_seconds=0,
                    ))

        if result.statistics.route_distance_meters > snapshot.total_distance_meters:
            issues.append(ValidationIssue(
                code="MOVEMENT_BEYOND_ROUTE",
                message=f"Driver {result.driver_id} exceeded route length",
                severity="ERROR",
            ))
        contract = validate_observation_contract(result)
        issues.extend(contract.issues)
        if result.statistics.total_driving_seconds / 60 > 100_000_000:
            issues.append(ValidationIssue(
                code="INVALID_DRIVING_TOTAL",
                message="Driving duration is implausibly large",
                severity="ERROR",
            ))
    for result in driver_results:
        if result.statistics.compliance_violation_count:
            issues.append(ValidationIssue(
                code="COMPLIANCE_VIOLATION",
                message=f"Driver {result.driver_id} recorded compliance violations",
                severity="ERROR",
            ))
    valid = not any(issue.severity == "ERROR" for issue in issues)
    return ValidationResult(valid=valid, issues=tuple(issues))
