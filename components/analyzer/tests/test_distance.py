from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from components.analyzer.engine.distance import (
    displacement_speed_kmh,
    geodesic_distance_and_bearing,
)
from components.analyzer.engine.models import GPSObservation
from components.analyzer.engine.trajectory import build_intervals


def test_wgs84_distance_identical_points_and_bearing() -> None:
    distance, bearing = geodesic_distance_and_bearing(0, 0, 0, 1)
    assert distance == pytest.approx(111_319.49, abs=1)
    assert bearing == pytest.approx(90)
    assert geodesic_distance_and_bearing(0, 0, 0, 0) == (0, None)


def test_speed_conversion_and_timezone_normalization() -> None:
    assert displacement_speed_kmh(100, 10) == pytest.approx(36)
    at_plus_five = datetime(2026, 1, 1, 5, tzinfo=timezone(timedelta(hours=5)))
    observation = GPSObservation(
        driver_id=uuid4(), recorded_at=at_plus_five, latitude=0, longitude=0
    )
    assert observation.recorded_at == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_interval_speed_uses_each_elapsed_duration() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    observations = [
        (0, GPSObservation(driver_id=driver_id, recorded_at=start, latitude=0, longitude=0)),
        (1, GPSObservation(
            driver_id=driver_id,
            recorded_at=start + timedelta(seconds=60),
            latitude=0,
            longitude=0.001,
        )),
    ]
    interval = build_intervals(observations)[0]
    assert interval.elapsed_seconds == 60
    assert interval.estimated_speed_kmh == pytest.approx(
        interval.geodesic_distance_meters / 60 * 3.6
    )


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(91, 0), (0, 181), (float("nan"), 0), (0, float("inf"))],
)
def test_observation_rejects_invalid_coordinates(latitude: float, longitude: float) -> None:
    with pytest.raises(ValueError):
        GPSObservation(
            driver_id=uuid4(),
            recorded_at=datetime.now(timezone.utc),
            latitude=latitude,
            longitude=longitude,
        )


def test_observation_rejects_naive_timestamp() -> None:
    with pytest.raises(ValueError, match="timezone"):
        GPSObservation(
            driver_id=uuid4(),
            recorded_at=datetime(2026, 1, 1),
            latitude=0,
            longitude=0,
        )
