import random
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ActiveAnomaly:
    kind: str
    ends_at_seconds: float
    magnitude_kmh: float = 0.0
    started_at: datetime | None = None
    maximum_true_speed_kmh: float = 0.0
    average_true_speed_kmh: float = 0.0
    speed_samples: int = 0
    maximum_limit_kmh: float = 0.0


class AnomalyScheduler:
    def __init__(
        self,
        seed: int,
        gps_frequency_per_hour: float,
        gps_duration_min: float,
        gps_duration_max: float,
        speeding_frequency_per_hour: float,
        speeding_duration_min: float,
        speeding_duration_max: float,
        speeding_magnitude_kmh: float,
    ) -> None:
        self.gps_rng = random.Random(seed ^ 0x475053)
        self.speed_rng = random.Random(seed ^ 0x53505044)
        self.gps_frequency = max(0.0, gps_frequency_per_hour)
        self.gps_duration_min = gps_duration_min
        self.gps_duration_max = gps_duration_max
        self.speed_frequency = max(0.0, speeding_frequency_per_hour)
        self.speed_duration_min = speeding_duration_min
        self.speed_duration_max = speeding_duration_max
        self.speed_magnitude = speeding_magnitude_kmh
        self.gps_active: ActiveAnomaly | None = None
        self.speed_active: ActiveAnomaly | None = None
        self.next_gps_seconds = self._next_interval(gps_frequency_per_hour, self.gps_rng)
        self.next_speed_seconds = self._next_interval(speeding_frequency_per_hour, self.speed_rng)
        self.elapsed_driving_seconds = 0.0

    @staticmethod
    def _next_interval(frequency_per_hour: float, rng: random.Random) -> float:
        if frequency_per_hour <= 0:
            return float("inf")
        mean_seconds = 3600.0 / frequency_per_hour
        return rng.expovariate(1.0 / mean_seconds)

    def step(
        self,
        dt_seconds: float,
        is_driving: bool,
        current_at: datetime,
    ) -> tuple[bool, bool]:
        if not is_driving:
            return bool(self.gps_active), bool(self.speed_active)
        self.elapsed_driving_seconds += dt_seconds

        if self.gps_active and self.elapsed_driving_seconds >= self.gps_active.ends_at_seconds:
            self.gps_active = None
        if self.speed_active and self.elapsed_driving_seconds >= self.speed_active.ends_at_seconds:
            self.speed_active = None

        if self.gps_active is None and self.elapsed_driving_seconds >= self.next_gps_seconds:
            duration = self.gps_rng.uniform(self.gps_duration_min, self.gps_duration_max)
            self.gps_active = ActiveAnomaly(
                kind="GPS_FAILURE",
                ends_at_seconds=self.elapsed_driving_seconds + duration,
                started_at=current_at,
            )
            self.next_gps_seconds = self.elapsed_driving_seconds + self._next_interval(
                self.gps_frequency,
                self.gps_rng,
            )

        if self.speed_active is None and self.elapsed_driving_seconds >= self.next_speed_seconds:
            duration = self.speed_rng.uniform(self.speed_duration_min, self.speed_duration_max)
            self.speed_active = ActiveAnomaly(
                kind="SPEEDING",
                ends_at_seconds=self.elapsed_driving_seconds + duration,
                magnitude_kmh=self.speed_magnitude,
                started_at=current_at,
            )
            self.next_speed_seconds = self.elapsed_driving_seconds + self._next_interval(
                self.speed_frequency,
                self.speed_rng,
            )
        return bool(self.gps_active), bool(self.speed_active)
