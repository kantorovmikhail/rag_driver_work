from dataclasses import dataclass
from collections.abc import Sequence

from ..configuration import OutlierDetectionConfig
from ..distance import geodesic_distance_and_bearing
from ..models import GPSObservation, ObservationInterval


@dataclass(frozen=True)
class ReturnPatternFinding:
    observation_index: int
    first_interval_index: int
    jump_distance_meters: float
    return_distance_meters: float
    left_speed_kmh: float
    right_speed_kmh: float


class ReturnPatternOutlierDetector:
    def detect(
        self,
        observations: Sequence[GPSObservation],
        intervals: Sequence[ObservationInterval],
        blocked_interval_indices: set[int],
        config: OutlierDetectionConfig,
    ) -> list[ReturnPatternFinding]:
        findings: list[ReturnPatternFinding] = []
        for point_index in range(1, len(observations) - 1):
            left_index = point_index - 1
            right_index = point_index
            if left_index in blocked_interval_indices or right_index in blocked_interval_indices:
                continue
            left_interval = intervals[left_index]
            right_interval = intervals[right_index]
            left_speed = left_interval.estimated_speed_kmh
            right_speed = right_interval.estimated_speed_kmh
            if (
                left_speed is None
                or right_speed is None
                or min(left_speed, right_speed) < config.suspicious_speed_kmh
            ):
                continue
            prior = observations[point_index - 1]
            suspect = observations[point_index]
            following = observations[point_index + 1]
            jump, _ = geodesic_distance_and_bearing(
                prior.latitude, prior.longitude, suspect.latitude, suspect.longitude
            )
            returned, _ = geodesic_distance_and_bearing(
                prior.latitude, prior.longitude, following.latitude, following.longitude
            )
            if jump >= config.minimum_jump_meters and returned <= config.return_radius_meters:
                findings.append(ReturnPatternFinding(
                    observation_index=point_index,
                    first_interval_index=left_index,
                    jump_distance_meters=jump,
                    return_distance_meters=returned,
                    left_speed_kmh=left_speed,
                    right_speed_kmh=right_speed,
                ))
        return findings
