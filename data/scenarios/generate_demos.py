import argparse
import copy
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
MANIFEST_DIR = Path(__file__).resolve().parent / "manifests"
CORE_URL = "http://127.0.0.1:18080"
GENERATOR_URL = "http://127.0.0.1:18081"

SCENARIOS = (
    {
        "name": "DEMO_Baseline",
        "description": "Session 05 baseline dataset; no injected GPS failures or speeding.",
        "route_id": "short",
        "driver_count": 1,
        "sampling_interval": 60,
        "profile": "MODERATE",
        "gps_frequency": 0.0,
        "speeding_frequency": 0.0,
        "seed": 20260501,
    },
    {
        "name": "DEMO_GPS_Failures",
        "description": "Session 05 GPS failure demonstration on the Northern route.",
        "route_id": "northern",
        "driver_count": 2,
        "sampling_interval": 30,
        "profile": "MODERATE",
        "gps_frequency": 2.0,
        "speeding_frequency": 0.0,
        "seed": 20260502,
    },
    {
        "name": "DEMO_Speeding",
        "description": "Session 05 speeding demonstration on the Northern route.",
        "route_id": "northern",
        "driver_count": 2,
        "sampling_interval": 30,
        "profile": "MODERATE",
        "gps_frequency": 0.0,
        "speeding_frequency": 2.0,
        "seed": 20260503,
    },
    {
        "name": "DEMO_Mixed",
        "description": "Session 05 mixed driver profiles and GPS/speeding anomalies.",
        "route_id": "southern",
        "driver_count": 3,
        "sampling_interval": 60,
        "profile": "MIXED",
        "gps_frequency": 0.5,
        "speeding_frequency": 0.5,
        "seed": 20260504,
        "profiles": ("CALM", "MODERATE", "AGGRESSIVE"),
    },
)


def request_json(url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc


def generation_config(scenario: dict[str, Any], test_id: str) -> dict[str, Any]:
    config = json.loads(
        (ROOT / "contracts/examples/baseline.json").read_text(encoding="utf-8")
    )
    config["target_test_id"] = test_id
    config["start_at"] = "2026-01-05T00:00:00Z"
    config["driver_count"] = scenario["driver_count"]
    config["gps_sampling_interval_seconds"] = scenario["sampling_interval"]
    config["route"]["route_id"] = scenario["route_id"]
    config["driving_profile"] = scenario["profile"]
    config["gps_failures"].update({
        "frequency_per_driving_hour": scenario["gps_frequency"],
        "duration_seconds_min": 600 if scenario["gps_frequency"] else 0,
        "duration_seconds_max": 1800 if scenario["gps_frequency"] else 0,
    })
    config["speeding"].update({
        "frequency_per_driving_hour": scenario["speeding_frequency"],
        "duration_seconds_min": 300 if scenario["speeding_frequency"] else 1,
        "duration_seconds_max": 900 if scenario["speeding_frequency"] else 1,
        "magnitude_kmh": 20 if scenario["speeding_frequency"] else 0,
    })
    config["random_seed"] = scenario["seed"]
    config["generation_mode"] = "REPLACE"
    config["finish_condition"] = {"type": "END_OF_ROUTE"}
    profiles = scenario.get("profiles")
    config["driver_overrides"] = (
        [
            {"driver_index": index, "driving_profile": profile}
            for index, profile in enumerate(profiles)
        ]
        if profiles
        else []
    )
    return config


def create_scenario(
    scenario: dict[str, Any],
    timeout_seconds: int,
    core_url: str,
    generator_url: str,
    resume_test_id: str | None,
) -> dict[str, Any]:
    tests = request_json(f"{core_url}/api/v1/tests?limit=100")["items"]
    existing = next(
        (test for test in tests if test["name"] == scenario["name"]),
        None,
    )
    previous_jobs = []
    if existing is not None:
        if (
            resume_test_id != existing["id"]
            or existing["description"] != scenario["description"]
            or existing["status"] != "EMPTY"
            or existing["dataset_revision"] != 0
        ):
            raise RuntimeError(
                f'{scenario["name"]} already exists; refusing to overwrite or reuse it.'
            )
        jobs = request_json(
            f'{core_url}/api/v1/jobs?test_id={urllib.parse.quote(existing["id"])}&limit=100'
        )["items"]
        if any(job["status"] in ("PENDING", "RUNNING", "CANCELLING") for job in jobs):
            raise RuntimeError(f'{scenario["name"]} has an active job and cannot be resumed.')
        previous_jobs = [
            {"id": item["id"], "status": item["status"]}
            for item in jobs
        ]
        test = existing
    else:
        if resume_test_id is not None:
            raise RuntimeError("The requested resume ID does not match an existing scenario.")
        test = request_json(
            f"{core_url}/api/v1/tests",
            {"name": scenario["name"], "description": scenario["description"]},
        )

    route = request_json(
        f'{generator_url}/api/v1/routes/{urllib.parse.quote(scenario["route_id"])}/preview'
    )
    route_export = json.loads(
        (ROOT / f'docs/exports/{scenario["route_id"]}.json').read_text(encoding="utf-8")
    )
    map_checksum = route_export["provider"]["map_dataset_checksum"]
    if route["content_checksum"] != route_export["content_checksum"]:
        raise RuntimeError(f'{scenario["route_id"]} snapshot checksum does not match its export.')

    config = generation_config(scenario, test["id"])
    job = request_json(
        f"{generator_url}/api/v1/generation/jobs",
        {"generation": config},
    )
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        job = request_json(f'{generator_url}/api/v1/generation/jobs/{job["id"]}')
        if job["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
            break
        time.sleep(2)
    else:
        raise TimeoutError(f'{scenario["name"]} generation did not finish in time.')

    if job["status"] != "COMPLETED":
        raise RuntimeError(
            f'{scenario["name"]} ended with {job["status"]}: '
            f'{json.dumps(job.get("error_details"), sort_keys=True)}'
        )

    result = request_json(
        f'{generator_url}/api/v1/generation/jobs/{job["id"]}/result'
    )
    if not result.get("validation", {}).get("valid"):
        raise RuntimeError(f'{scenario["name"]} returned an invalid simulation result.')
    refreshed_test = request_json(f'{core_url}/api/v1/tests/{test["id"]}')
    stats = request_json(f'{core_url}/api/v1/tests/{test["id"]}/statistics')
    if refreshed_test["dataset_revision"] != 1 or refreshed_test["status"] != "READY":
        raise RuntimeError(f'{scenario["name"]} did not publish revision 1.')
    if stats["counts"]["users"] != scenario["driver_count"]:
        raise RuntimeError(f'{scenario["name"]} published an unexpected driver count.')

    manifest = {
        "scenario": scenario["name"],
        "test_id": test["id"],
        "job_id": job["id"],
        "job_status": job["status"],
        "dataset_revision": refreshed_test["dataset_revision"],
        "previous_jobs": previous_jobs,
        "route_id": scenario["route_id"],
        "route_snapshot_checksum": route["content_checksum"],
        "map_dataset_identity": route_export["provider"]["map_dataset_identity"],
        "map_dataset_checksum": map_checksum,
        "simulation_version": result.get("simulation_version"),
        "historical_range": {
            "start_at": result.get("historical_start_at"),
            "end_at": result.get("historical_end_at"),
        },
        "effective_driver_profiles": [
            driver.get("profile") for driver in result.get("driver_statistics", [])
        ],
        "random_seed": config["random_seed"],
        "configuration": config,
        "result_summary": result,
        "validation": result["validation"],
        "statistics": stats["counts"],
    }
    manifest_path = MANIFEST_DIR / f'{scenario["name"]}.json'
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def refresh_manifests(generator_url: str) -> list[dict[str, Any]]:
    refreshed = []
    for path in sorted(MANIFEST_DIR.glob("DEMO_*.json")):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        result = request_json(
            f'{generator_url}/api/v1/generation/jobs/{manifest["job_id"]}/result'
        )
        manifest["simulation_version"] = result.get("simulation_version")
        manifest["historical_range"] = {
            "start_at": result.get("historical_start_at"),
            "end_at": result.get("historical_end_at"),
        }
        manifest["effective_driver_profiles"] = [
            driver.get("profile") for driver in result.get("driver_statistics", [])
        ]
        manifest["result_summary"] = result
        path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        refreshed.append({
            "scenario": manifest["scenario"],
            "job_id": manifest["job_id"],
            "effective_driver_profiles": manifest["effective_driver_profiles"],
        })
    return refreshed


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create isolated Session 05 demo datasets through the public APIs."
    )
    parser.add_argument("--core-url", default=CORE_URL)
    parser.add_argument("--generator-url", default=GENERATOR_URL)
    parser.add_argument("--timeout-seconds", type=int, default=3600)
    parser.add_argument(
        "--scenario",
        action="append",
        choices=[item["name"] for item in SCENARIOS],
        help="Create only the selected scenario; may be supplied more than once.",
    )
    parser.add_argument(
        "--resume-empty-test-id",
        help="Explicitly resume this matching, empty revision-0 scenario environment.",
    )
    parser.add_argument(
        "--refresh-manifests",
        action="store_true",
        help="Refresh persisted summaries from completed jobs without changing datasets.",
    )
    args = parser.parse_args()

    if args.refresh_manifests:
        if args.scenario or args.resume_empty_test_id:
            parser.error("--refresh-manifests cannot be combined with scenario selection or resume.")
        print(json.dumps(
            refresh_manifests(args.generator_url.rstrip("/")),
            indent=2,
            sort_keys=True,
        ))
        return

    summaries = []
    selected_scenarios = [
        scenario
        for scenario in SCENARIOS
        if args.scenario is None or scenario["name"] in args.scenario
    ]
    if args.resume_empty_test_id and len(selected_scenarios) != 1:
        parser.error("--resume-empty-test-id requires exactly one --scenario.")
    for scenario in selected_scenarios:
        summaries.append(
            create_scenario(
                copy.deepcopy(scenario),
                args.timeout_seconds,
                args.core_url.rstrip("/"),
                args.generator_url.rstrip("/"),
                args.resume_empty_test_id,
            )
        )
    print(json.dumps(summaries, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
