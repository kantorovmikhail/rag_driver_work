from collections.abc import Sequence

from .distance import displacement_speed_kmh, geodesic_distance_and_bearing
from .models import GPSObservation, ObservationInterval


def build_intervals(
    indexed_observations: Sequence[tuple[int, GPSObservation]],
) -> list[ObservationInterval]:
    intervals: list[ObservationInterval] = []
    for (start_index, start), (end_index, end) in zip(
        indexed_observations,
        indexed_observations[1:],
    ):
        elapsed = (end.recorded_at - start.recorded_at).total_seconds()
        if elapsed <= 0:
            raise ValueError("Observations must have strictly increasing timestamps")
        distance, bearing = geodesic_distance_and_bearing(
            start.latitude,
            start.longitude,
            end.latitude,
            end.longitude,
        )
        intervals.append(ObservationInterval(
            driver_id=start.driver_id,
            start_observation_index=start_index,
            end_observation_index=end_index,
            started_at=start.recorded_at,
            ended_at=end.recorded_at,
            elapsed_seconds=elapsed,
            geodesic_distance_meters=distance,
            estimated_speed_kmh=displacement_speed_kmh(distance, elapsed),
            bearing_degrees=bearing,
        ))
    return intervals
