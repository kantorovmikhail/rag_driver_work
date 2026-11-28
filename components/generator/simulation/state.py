from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class ActivityState(str, Enum):
    DRIVING = "DRIVING"
    SHORT_STOP = "SHORT_STOP"
    BREAK = "BREAK"
    DAILY_REST = "DAILY_REST"
    WEEKLY_REST = "WEEKLY_REST"
    FINISHED = "FINISHED"


@dataclass
class SimulationState:
    activity: ActivityState = ActivityState.DRIVING
    route_distance_meters: float = 0.0
    vehicle_speed_mps: float = 0.0
    elapsed_seconds: float = 0.0
    continuous_driving_seconds: float = 0.0
    daily_driving_seconds: float = 0.0
    weekly_driving_seconds: float = 0.0
    gps_recording_available: bool = True
    gps_failure_active: bool = False
    speeding_active: bool = False
