from datetime import datetime, timedelta


class SimulationClock:
    def __init__(self, start_at: datetime, time_step_seconds: float = 1.0) -> None:
        if start_at.tzinfo is None:
            raise ValueError("Simulation start time must be timezone-aware")
        if time_step_seconds <= 0:
            raise ValueError("Simulation time step must be positive")
        self.start_at = start_at
        self.current_at = start_at
        self.time_step_seconds = float(time_step_seconds)
        self.elapsed_seconds = 0.0

    def advance(self, seconds: float | None = None) -> datetime:
        delta = self.time_step_seconds if seconds is None else float(seconds)
        if delta < 0:
            raise ValueError("Cannot advance the simulation clock backwards")
        self.current_at += timedelta(seconds=delta)
        self.elapsed_seconds += delta
        return self.current_at
