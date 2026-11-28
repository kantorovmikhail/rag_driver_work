import argparse
import json
import os
from pathlib import Path

from .cache import RouteSnapshotCache, build_cache_key
from .export import export_geojson, export_html, export_json
from .presets import PREDEFINED_ROUTES, get_predefined_waypoints
from .snapshots import lookup_route_position, validate_snapshot
from .valhalla_provider import ValhallaRoutingProvider
from .models import TruckRoutingConfig, Waypoint


def _provider() -> ValhallaRoutingProvider:
    return ValhallaRoutingProvider(
        endpoint=os.getenv("ROUTING_ENDPOINT", "http://routing:8002"),
        timeout_seconds=float(os.getenv("ROUTING_TIMEOUT_SECONDS", "30")),
        retries=int(os.getenv("ROUTING_RETRIES", "2")),
        map_dataset_identity=os.getenv(
            "VALHALLA_MAP_DATASET_ID",
            "geofabrik:kazakhstan",
        ),
        map_dataset_checksum=os.getenv("VALHALLA_MAP_CHECKSUM", "UNKNOWN"),
        osm_pbf_path=os.getenv("OSM_PBF_PATH"),
        osm_index_path=os.getenv("OSM_WAY_INDEX_PATH"),
    )


def _cache() -> RouteSnapshotCache:
    return RouteSnapshotCache(os.getenv("ROUTE_CACHE_DIR", "./data/route-cache"))


def _build(args: argparse.Namespace) -> int:
    if args.route:
        name = args.route
        waypoints = get_predefined_waypoints(args.route)
    else:
        name = args.name or "custom-route"
        waypoints = []
        for value in args.waypoint:
            parts = value.rsplit(":", 1)
            if len(parts) != 2:
                raise SystemExit("Custom waypoint must be NAME:LAT,LON")
            name_part, coordinate = parts
            latitude_text, longitude_text = coordinate.split(",", 1)
            waypoints.append(Waypoint(
                name=name_part,
                latitude=float(latitude_text),
                longitude=float(longitude_text),
            ))
        if len(waypoints) < 2:
            raise SystemExit("Custom routes require at least two waypoints")

    truck = TruckRoutingConfig(
        gross_vehicle_weight_tonnes=args.weight,
        height_meters=args.height,
        width_meters=args.width,
        length_meters=args.length,
        axle_load_tonnes=args.axle_load,
    )
    provider = _provider()
    key = build_cache_key(
        waypoints,
        "VALHALLA",
        provider.provider_version,
        provider.map_dataset_checksum,
        truck,
    )
    cache = _cache()
    snapshot = cache.get(key)
    if snapshot is None:
        snapshot = provider.build_route(name, waypoints, truck)
        cache.put(key, snapshot)
        source = "provider"
    else:
        source = "cache"

    if args.export_dir:
        export_dir = Path(args.export_dir)
        export_json(snapshot, export_dir / f"{name}.json")
        export_geojson(snapshot, export_dir / f"{name}.geojson")
        export_html(snapshot, export_dir / f"{name}.html")

    print(json.dumps({
        "route_name": snapshot.route_name,
        "source": source,
        "cache_key": key,
        "total_distance_meters": snapshot.total_distance_meters,
        "legs": len(snapshot.legs),
        "geometry_points": len(snapshot.geometry),
        "road_segments": len(snapshot.road_segments),
        "snapshot_checksum": snapshot.content_checksum,
    }, indent=2))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="gps-routing")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("routes")
    subparsers.add_parser("ready")

    build = subparsers.add_parser("build")
    build.add_argument("--route", choices=sorted(PREDEFINED_ROUTES))
    build.add_argument("--name")
    build.add_argument("--waypoint", action="append", default=[], help="NAME:LAT,LON")
    build.add_argument("--weight", type=float, default=40.0)
    build.add_argument("--height", type=float, default=4.0)
    build.add_argument("--width", type=float, default=2.55)
    build.add_argument("--length", type=float, default=18.75)
    build.add_argument("--axle-load", type=float, default=11.5)
    build.add_argument("--export-dir")

    validate = subparsers.add_parser("validate")
    validate.add_argument("snapshot")

    inspect = subparsers.add_parser("inspect")
    inspect.add_argument("snapshot")
    inspect.add_argument("distance_meters", type=float)

    args = parser.parse_args()
    if args.command == "routes":
        for route_id in sorted(PREDEFINED_ROUTES):
            print(route_id)
        return
    if args.command == "ready":
        provider = _provider()
        print(json.dumps({"ready": provider.health_check(), "capabilities": provider.capabilities()}))
        return
    if args.command == "build":
        raise SystemExit(_build(args))
    if args.command == "validate":
        from .snapshots import load_snapshot

        snapshot = load_snapshot(Path(args.snapshot))
        print(json.dumps({"valid": validate_snapshot(snapshot)}))
        return
    if args.command == "inspect":
        from .snapshots import load_snapshot

        snapshot = load_snapshot(Path(args.snapshot))
        position = lookup_route_position(snapshot, args.distance_meters)
        leg = position["route_leg"]
        segment = position["road_segment"]
        print(json.dumps({
            "latitude": position["latitude"],
            "longitude": position["longitude"],
            "route_leg": leg.model_dump(mode="json") if leg else None,
            "road_segment": segment.model_dump(mode="json") if segment else None,
            "distance_remaining_meters": position["distance_remaining_meters"],
            "road_attributes": {
                key: value.model_dump(mode="json")
                for key, value in position["road_attributes"].items()
            },
        }, indent=2))


if __name__ == "__main__":
    main()
