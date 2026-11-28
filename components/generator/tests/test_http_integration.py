import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import pytest


CORE_URL = "http://127.0.0.1:18080"
GENERATOR_URL = "http://127.0.0.1:18081"


def get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return response.status, response.read().decode("utf-8")
    except Exception as exc:
        pytest.fail(f"HTTP request failed for {url}: {exc}")


def get_status_and_body(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


@pytest.mark.integration
def test_live_http_health_and_navigation():
    core_status, _ = get(CORE_URL + "/health/ready")
    generator_status, _ = get(GENERATOR_URL + "/health/ready")
    assert core_status == 200
    assert generator_status == 200

    _, core_html = get(CORE_URL + "/")
    assert f'href="{GENERATOR_URL}/"' in core_html

    _, generator_html = get(GENERATOR_URL + "/")
    assert f'href="{CORE_URL}/"' in generator_html


@pytest.mark.integration
def test_shared_static_assets():
    for base in (CORE_URL, GENERATOR_URL):
        for asset in ("design-system.css", "htmx.min.js"):
            status, body = get(f"{base}/static/{asset}?v=20261125")
            assert status == 200
            assert body

    status, generator_css = get(GENERATOR_URL + "/static/generator.css?v=20261125")
    assert status == 200
    assert ".form-card" in generator_css


@pytest.mark.integration
def test_test_detail_navigation_and_selection():
    _, tests = get(CORE_URL + "/api/v1/tests?limit=100")
    test_items = json.loads(tests)["items"]
    populated = [item for item in test_items if item["dataset_revision"] > 0]
    assert populated
    test = populated[0]

    _, detail_html = get(f"{CORE_URL}/tests/{test['id']}")
    assert f"{GENERATOR_URL}/?test_id={test['id']}" in detail_html
    assert 'href="#gps-tracks"' in detail_html
    assert 'id="gps-tracks"' in detail_html
    assert "Select all" in detail_html

    _, generator_html = get(f"{GENERATOR_URL}/?test_id={test['id']}")
    assert f'value="{test["id"]}" selected' in generator_html


@pytest.mark.integration
def test_driver_directory_is_scoped_and_contains_only_nonprivileged_identity():
    _, tests_body = get(CORE_URL + "/api/v1/tests?limit=100")
    populated = [
        item for item in json.loads(tests_body)["items"]
        if item["dataset_revision"] > 0
    ]
    assert len(populated) >= 2
    first, second = populated[:2]

    _, first_body = get(f"{CORE_URL}/api/v1/tests/{first['id']}/drivers")
    _, second_body = get(f"{CORE_URL}/api/v1/tests/{second['id']}/drivers")
    first_directory = json.loads(first_body)
    second_directory = json.loads(second_body)

    assert first_directory["test_id"] == first["id"]
    assert first_directory["dataset_revision"] == first["dataset_revision"]
    assert first_directory["drivers"]
    assert all(
        set(driver) == {
            "driver_id",
            "first_name",
            "last_name",
            "display_name",
            "driver_code",
        }
        for driver in first_directory["drivers"]
    )
    assert not ({"ground_truth_events", "configuration", "route_snapshots"} & set(first_directory))
    assert {
        driver["driver_id"] for driver in first_directory["drivers"]
    }.isdisjoint({
        driver["driver_id"] for driver in second_directory["drivers"]
    })
    assert all(
        driver["driver_code"].startswith("DR-")
        for driver in first_directory["drivers"] + second_directory["drivers"]
    )


@pytest.mark.integration
def test_active_dataset_gps_tracks_are_bounded_and_revision_scoped():
    _, tests = get(CORE_URL + "/api/v1/tests?limit=100")
    populated = [
        item for item in json.loads(tests)["items"]
        if item["dataset_revision"] > 0
    ]
    assert populated
    test = populated[0]
    _, drivers_body = get(f"{CORE_URL}/api/v1/tests/{test['id']}/gps/drivers")
    drivers_data = json.loads(drivers_body)
    assert drivers_data["dataset_revision"] == test["dataset_revision"]
    assert drivers_data["drivers"]
    assert all(driver["driver_code"].startswith("DR-") for driver in drivers_data["drivers"])

    selected = drivers_data["drivers"][:2]
    params = [
        ("driver_id", driver["id"])
        for driver in selected
    ] + [
        ("dataset_revision", str(test["dataset_revision"])),
        ("max_points_per_driver", "100"),
    ]
    tracks_url = (
        f"{CORE_URL}/api/v1/tests/{test['id']}/gps/tracks?"
        + urllib.parse.urlencode(params)
    )
    status, tracks_body = get_status_and_body(tracks_url)
    assert status == 200
    tracks = json.loads(tracks_body)
    assert tracks["actual_observation_count"] == sum(
        driver["observation_count"] for driver in selected
    )
    assert tracks["displayed_point_count"] <= 100 * len(selected)
    assert {track["driver_id"] for track in tracks["tracks"]} == {
        driver["id"] for driver in selected
    }
    for track in tracks["tracks"]:
        assert track["driver_code"].startswith("DR-")
        assert track["display_name"]
        assert track["actual_observation_count"] > 0
        assert track["displayed_point_count"] == len(track["points"])
        assert track["points"][0]["recorded_at"] == selected[
            [driver["id"] for driver in selected].index(track["driver_id"])
        ]["first_recorded_at"]
        assert track["points"][-1]["recorded_at"] == selected[
            [driver["id"] for driver in selected].index(track["driver_id"])
        ]["last_recorded_at"]

    first_driver = selected[0]
    range_start = datetime.fromisoformat(first_driver["first_recorded_at"])
    range_end = datetime.fromisoformat(first_driver["last_recorded_at"])
    window_start = range_start + (range_end - range_start) / 2
    window_params = urllib.parse.urlencode([
        ("driver_id", first_driver["id"]),
        ("start_at", window_start.isoformat()),
        ("end_at", range_end.isoformat()),
        ("dataset_revision", str(test["dataset_revision"])),
        ("max_points_per_driver", "100"),
    ])
    window_status, window_body = get_status_and_body(
        f"{CORE_URL}/api/v1/tests/{test['id']}/gps/tracks?{window_params}"
    )
    assert window_status == 200
    window_track = json.loads(window_body)["tracks"][0]
    assert window_track["actual_observation_count"] <= first_driver["observation_count"]
    assert all(
        window_start <= datetime.fromisoformat(point["recorded_at"]) <= range_end
        for point in window_track["points"]
    )

    stale_params = params.copy()
    stale_params[-2] = ("dataset_revision", str(test["dataset_revision"] + 1))
    stale_url = (
        f"{CORE_URL}/api/v1/tests/{test['id']}/gps/tracks?"
        + urllib.parse.urlencode(stale_params)
    )
    stale_status, _ = get_status_and_body(stale_url)
    assert stale_status == 409

    one_sided = urllib.parse.urlencode([
        ("driver_id", selected[0]["id"]),
        ("start_at", "2026-01-01T00:00:00Z"),
    ])
    invalid_status, _ = get_status_and_body(
        f"{CORE_URL}/api/v1/tests/{test['id']}/gps/tracks?{one_sided}"
    )
    assert invalid_status == 422


@pytest.mark.integration
def test_empty_dataset_has_no_gps_drivers():
    _, tests = get(CORE_URL + "/api/v1/tests?limit=100")
    empty = next(
        (item for item in json.loads(tests)["items"] if item["dataset_revision"] == 0),
        None,
    )
    if empty is None:
        pytest.skip("No empty test environment is available.")

    _, body = get(f"{CORE_URL}/api/v1/tests/{empty['id']}/gps/drivers")
    result = json.loads(body)
    assert result["dataset_revision"] == 0
    assert result["drivers"] == []
