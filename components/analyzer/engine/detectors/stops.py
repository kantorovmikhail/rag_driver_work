from dataclasses import dataclass
from collections.abc import Sequence

from ..configuration import StopDetectionConfig
from ..distance import geodesic_distance_and_bearing
from ..models import GPSObservation


@dataclass(frozen=True)
class AnchorStopFinding:
    first_observation_index: int
    last_observation_index: int
    center_latitude: float
    center_longitude: float
    maximum_deviation_meters: float


class AnchorRadiusStopDetector:
    def detect(
        self,
        observations: Sequence[GPSObservation],
        blocked_interval_indices: set[int],
        config: StopDetectionConfig,
    ) -> list[AnchorStopFinding]:
        findings: list[AnchorStopFinding] = []
        start = 0
        while start < len(observations):
            end = start
            anchor = observations[start]
            while end + 1 < len(observations):
                interval_index = end
                if interval_index in blocked_interval_indices:
                    break
                candidate = observations[end + 1]
                distance, _ = geodesic_distance_and_bearing(
                    anchor.latitude, anchor.longitude, candidate.latitude, candidate.longitude
                )
                if distance > config.radius_meters:
                    break
                end += 1
            if (
                end > start
                and end - start + 1 >= config.minimum_observations
                and (observations[end].recorded_at - observations[start].recorded_at).total_seconds()
                >= config.minimum_duration_seconds
            ):
                points = observations[start:end + 1]
                center_lat = anchor.latitude
                center_lon = anchor.longitude
                maximum_deviation = max(
                    geodesic_distance_and_bearing(
                        center_lat, center_lon, point.latitude, point.longitude
                    )[0]
                    for point in points
                )
                findings.append(AnchorStopFinding(
                    first_observation_index=start,
                    last_observation_index=end,
                    center_latitude=center_lat,
                    center_longitude=center_lon,
                    maximum_deviation_meters=maximum_deviation,
                ))
                start = end + 1
            else:
                start = max(start + 1, end + 1)
        return findings
