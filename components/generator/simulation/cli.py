import argparse
import json
from pathlib import Path
from uuid import UUID, NAMESPACE_URL, uuid5

from routing.snapshots import load_snapshot

from .configuration import load_generation_config
from .engine import SimulationEngine
from .export import export_simulation_directory


def _synthetic_driver_id(seed: int, index: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"gps-track-rag.synthetic-driver/{seed}/{index}")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="gps-simulation",
        description="Run deterministic synthetic GPS simulations from route snapshots",
    )
    parser.add_argument("--snapshot", required=True, help="Existing RouteSnapshot JSON path")
    parser.add_argument("--config", required=True, help="Generation configuration JSON path")
    parser.add_argument("--export-dir", help="Separate raw/ground-truth export directory")
    parser.add_argument("--seed", type=int, help="Override random seed")
    parser.add_argument("--profile", choices=["CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM"])
    parser.add_argument("--sampling-interval", type=int, help="Override GPS sampling interval seconds")
    parser.add_argument("--start-at", help="Historical ISO 8601 start timestamp")
    parser.add_argument("--time-step", type=float, default=1.0)
    parser.add_argument("--driver-count", type=int, help="Override number of synthetic drivers")
    args = parser.parse_args()

    config = load_generation_config(args.config)
    payload = config.model_dump(mode="python")
    if args.seed is not None:
        payload["random_seed"] = args.seed
    if args.profile is not None:
        payload["driving_profile"] = args.profile
    if args.sampling_interval is not None:
        payload["gps_sampling_interval_seconds"] = args.sampling_interval
    if args.driver_count is not None:
        payload["driver_count"] = args.driver_count
    if args.start_at is not None:
        payload["start_at"] = args.start_at
    config = type(config).model_validate(payload)

    snapshot = load_snapshot(Path(args.snapshot))
    ids = tuple(
        _synthetic_driver_id(config.random_seed, index)
        for index in range(config.driver_count)
    )
    result = SimulationEngine(config, snapshot, args.time_step).simulate(ids)

    if args.export_dir:
        export_simulation_directory(result, args.export_dir)

    print(json.dumps({
        "completion_status": result.completion_status,
        "valid": result.validation.valid,
        "route_snapshot_checksum": result.route_snapshot_checksum,
        "aggregate_statistics": result.aggregate_statistics,
        "driver_count": len(result.drivers),
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
