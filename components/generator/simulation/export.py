import csv
import json
from pathlib import Path
from typing import Iterable

from .models import GPSObservation, GroundTruthEvent, SimulationResult


def export_observations_csv(
    observations: Iterable[GPSObservation],
    path: str | Path,
) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["driver_id", "recorded_at", "latitude", "longitude"])
        for observation in observations:
            writer.writerow([
                str(observation.driver_id),
                observation.recorded_at.isoformat(),
                f"{observation.latitude:.7f}",
                f"{observation.longitude:.7f}",
            ])
    return destination


def export_ground_truth_jsonl(
    events: Iterable[GroundTruthEvent],
    path: str | Path,
) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(
                json.dumps(
                    event.model_dump(mode="json"),
                    sort_keys=True,
                    ensure_ascii=False,
                )
            )
            handle.write("\n")
    return destination


def export_metadata(result: SimulationResult, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return destination


def export_validation(result: SimulationResult, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result.validation.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return destination


def export_simulation_directory(result: SimulationResult, directory: str | Path) -> dict[str, Path]:
    destination = Path(directory)
    raw_observations: list[GPSObservation] = []
    ground_truth: list[GroundTruthEvent] = []
    for driver in result.drivers:
        raw_observations.extend(driver.observations)
        ground_truth.extend(driver.ground_truth_events)
    return {
        "observations": export_observations_csv(
            raw_observations,
            destination / "raw" / "observations.csv",
        ),
        "ground_truth": export_ground_truth_jsonl(
            ground_truth,
            destination / "ground-truth" / "events.jsonl",
        ),
        "metadata": export_metadata(result, destination / "metadata" / "simulation.json"),
        "validation": export_validation(result, destination / "validation" / "validation.json"),
    }
