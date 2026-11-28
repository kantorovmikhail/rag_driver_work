from dataclasses import dataclass


@dataclass(frozen=True)
class RestPolicy:
    max_continuous_driving_minutes: int = 270
    minimum_break_minutes: int = 45
    split_break_15_plus_30_minutes: bool = False
    standard_daily_driving_minutes: int = 540
    extended_daily_driving_minutes: int = 600
    max_extended_days_per_week: int = 2
    weekly_driving_minutes: int = 3360
    two_week_driving_minutes: int = 5400
    regular_daily_rest_minutes: int = 660
    split_daily_rest_180_plus_540_minutes: bool = False
    regular_weekly_rest_minutes: int = 2700
    allow_reduced_weekly_rest: bool = False


class RestScheduler:
    def __init__(self, policy: RestPolicy | None = None) -> None:
        self.policy = policy or RestPolicy()
        if self.policy.allow_reduced_weekly_rest:
            raise ValueError("Reduced weekly rest is disabled")

    def is_full_break(self, duration_seconds: float) -> bool:
        return duration_seconds >= self.policy.minimum_break_minutes * 60

    def is_valid_split_break(self, first_seconds: float, second_seconds: float) -> bool:
        if not self.policy.split_break_15_plus_30_minutes:
            return False
        return first_seconds >= 15 * 60 and second_seconds >= 30 * 60

    def is_valid_daily_rest(self, duration_seconds: float) -> bool:
        return duration_seconds >= self.policy.regular_daily_rest_minutes * 60

    def is_valid_split_daily_rest(self, first_seconds: float, second_seconds: float) -> bool:
        if not self.policy.split_daily_rest_180_plus_540_minutes:
            return False
        return first_seconds >= 180 * 60 and second_seconds >= 540 * 60

    def is_valid_weekly_rest(self, duration_seconds: float) -> bool:
        return duration_seconds >= self.policy.regular_weekly_rest_minutes * 60

    def needs_continuous_break(self, continuous_seconds: float) -> bool:
        return continuous_seconds >= self.policy.max_continuous_driving_minutes * 60

    def needs_daily_rest(
        self,
        daily_seconds: float,
        daily_limit_minutes: int | None = None,
    ) -> bool:
        limit_minutes = (
            self.policy.standard_daily_driving_minutes
            if daily_limit_minutes is None
            else daily_limit_minutes
        )
        return daily_seconds >= limit_minutes * 60

    def needs_weekly_rest(self, weekly_seconds: float) -> bool:
        return weekly_seconds >= self.policy.weekly_driving_minutes * 60

    def needs_two_week_rest(
        self,
        current_week_seconds: float,
        previous_week_seconds: float,
    ) -> bool:
        return (
            current_week_seconds + previous_week_seconds
            >= self.policy.two_week_driving_minutes * 60
        )
