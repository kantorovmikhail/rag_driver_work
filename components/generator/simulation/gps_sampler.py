import math
import random
from datetime import datetime

from routing.snapshots import lookup_route_position

from .models import GPSObservation


class GPSSampler:
    def __init__(
        self,
        driver_id,
        interval_seconds: int,
        horizontal_error_meters: float,
        include_stationary_variation: bool,
        seed: int,
    ) -> None:
        self.driver_id = driver_id
        self.interval_seconds = int(interval_seconds)
        self.horizontal_error_meters = float(horizontal_error_meters)
        self.include_stationary_variation = include_stationary_variation
        self.rng = random.Random(seed ^ 0x4750534E)
        self.next_sample_elapsed = float(interval_seconds)

    def due(self, elapsed_seconds: float) -> bool:
        return elapsed_seconds + 1e-9 >= self.next_sample_elapsed

    def mark_sampled(self, elapsed_seconds: float) -> None:
        self.next_sample_elapsed = elapsed_seconds + self.interval_seconds

    def add_terminal_due(self, elapsed_seconds: float) -> None:
        self.next_sample_elapsed = elapsed_seconds

    def sample(
        self,
        snapshot,
        route_distance_meters: float,
        recorded_at: datetime,
        moving: bool,
    ) -> GPSObservation:
        position = lookup_route_position(snapshot, route_distance_meters)
        latitude = float(position["latitude"])
        longitude = float(position["longitude"])
        if self.horizontal_error_meters > 0 and (
            moving or self.include_stationary_variation
        ):
            angle = self.rng.uniform(0.0, 2.0 * math.pi)
            radius = self.rng.uniform(0.0, self.horizontal_error_meters)
            latitude += (radius * math.cos(angle)) / 111_320.0
            longitude += (radius * math.sin(angle)) / (
                111_320.0 * max(0.1, math.cos(math.radians(latitude)))
            )
        latitude = max(-90.0, min(90.0, latitude))
        longitude = max(-180.0, min(180.0, longitude))
        return GPSObservation(
            driver_id=self.driver_id,
            recorded_at=recorded_at,
            latitude=latitude,
            longitude=longitude,
        )
