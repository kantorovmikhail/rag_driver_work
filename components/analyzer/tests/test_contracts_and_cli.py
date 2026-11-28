import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, validate

from components.analyzer.engine import AnalysisConfig, AnalysisEngine, GPSObservation

ROOT = Path(__file__).resolve().parents[3]


def test_json_schemas_and_baseline_example_validate() -> None:
    schemas = ROOT / "contracts" / "schemas"
    for name in (
        "analysis-config.schema.json",
        "analyzed-event.schema.json",
        "analysis-result.schema.json",
    ):
        schema = json.loads((schemas / name).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    config_schema = json.loads(
        (schemas / "analysis-config.schema.json").read_text(encoding="utf-8")
    )
    example = json.loads(
        (ROOT / "contracts/examples/analysis-baseline.json").read_text(encoding="utf-8")
    )
    validate(example, config_schema)


def test_emitted_events_and_manifest_match_formal_schemas() -> None:
    driver_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def track(seconds: list[int], longitudes: list[float]) -> list[GPSObservation]:
        return [
            GPSObservation(
                driver_id=driver_id,
                recorded_at=start + timedelta(seconds=second),
                latitude=0,
                longitude=longitude,
            )
            for second, longitude in zip(seconds, longitudes)
        ]

    inputs = [
        track([0, 60, 120], [0, .0025, .005]),
        track([0, 150, 300], [0, .00001, -.00001]),
        track([0, 60, 360, 420], [0, .0025, .005, .0075]),
        track([0, 30, 60], [0, .018, .00001]),
    ]
    results = [AnalysisEngine(AnalysisConfig()).analyze(rows) for rows in inputs]
    schemas = ROOT / "contracts/schemas"
    event_schema = json.loads(
        (schemas / "analyzed-event.schema.json").read_text(encoding="utf-8")
    )
    manifest_schema = json.loads(
        (schemas / "analysis-result.schema.json").read_text(encoding="utf-8")
    )
    for result in results:
        validate(result.manifest.model_dump(mode="json"), manifest_schema)
        for event in result.events:
            validate(event.model_dump(mode="json"), event_schema)
    event_types = {
        event.event_type for result in results for event in result.events
    }
    assert event_types == {"MOVEMENT", "STOP", "OBSERVATION_GAP", "GPS_OUTLIER"}


def test_cli_writes_exports_and_protects_existing_results(tmp_path: Path) -> None:
    input_path = tmp_path / "input.csv"
    input_path.write_text(
        "driver_id,recorded_at,latitude,longitude\n"
        "11111111-1111-4111-8111-111111111111,2026-01-01T00:00:00Z,0,0\n"
        "11111111-1111-4111-8111-111111111111,2026-01-01T00:01:00Z,0,0.0025\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "result"
    command = [
        sys.executable,
        "-m",
        "components.analyzer.cli",
        "analyze",
        "--input",
        str(input_path),
        "--config",
        str(ROOT / "components/analyzer/config/analysis-baseline.yaml"),
        "--output-dir",
        str(output_dir),
        "--include-intervals",
    ]
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    first = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    for name in (
        "events.jsonl",
        "driver-statistics.json",
        "dataset-statistics.json",
        "analysis-manifest.json",
        "data-quality-report.json",
        "intervals.jsonl",
    ):
        assert (output_dir / name).is_file()
    blocked = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert blocked.returncode == 2
    assert "use --force" in blocked.stderr
    forced = subprocess.run(
        [*command, "--force"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert forced.returncode == 0, forced.stderr


def test_cli_returns_data_quality_exit_code_for_invalid_records(tmp_path: Path) -> None:
    input_path = tmp_path / "invalid.csv"
    input_path.write_text(
        "driver_id,recorded_at,latitude,longitude\n"
        "11111111-1111-4111-8111-111111111111,2026-01-01T00:00:00Z,91,0\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "invalid-result"
    command = [
        sys.executable,
        "-m",
        "components.analyzer.cli",
        "analyze",
        "--input",
        str(input_path),
        "--config",
        str(ROOT / "components/analyzer/config/analysis-baseline.yaml"),
        "--output-dir",
        str(output_dir),
    ]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    quality = json.loads((output_dir / "data-quality-report.json").read_text())
    assert quality["error_count"] == 1
