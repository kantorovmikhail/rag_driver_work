from __future__ import annotations


class VehicleDynamics:
    def __init__(
        self,
        acceleration_mps2: float = 0.5,
        deceleration_mps2: float = 0.8,
        max_speed_kmh: float = 130.0,
    ) -> None:
        if acceleration_mps2 < 0 or deceleration_mps2 < 0:
            raise ValueError("Acceleration and deceleration must be non-negative")
        self.acceleration_mps2 = float(acceleration_mps2)
        self.deceleration_mps2 = float(deceleration_mps2)
        self.max_speed_kmh = float(max_speed_kmh)

    def step(
        self,
        current_speed_mps: float,
        target_speed_mps: float,
        dt_seconds: float,
    ) -> tuple[float, float]:
        if dt_seconds < 0:
            raise ValueError("Time step must be non-negative")
        target = min(float(target_speed_mps), self.max_speed_kmh / 3.6)
        if target >= current_speed_mps:
            next_speed = min(target, current_speed_mps + self.acceleration_mps2 * dt_seconds)
        else:
            next_speed = max(target, current_speed_mps - self.deceleration_mps2 * dt_seconds)
        next_speed = max(0.0, next_speed)
        distance = (current_speed_mps + next_speed) * 0.5 * dt_seconds
        return next_speed, distance

    advance = step
