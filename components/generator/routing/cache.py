import hashlib
import json
import os
import tempfile
from pathlib import Path

from pydantic import TypeAdapter

from .models import RouteSnapshot, TruckRoutingConfig, Waypoint
from .snapshots import validate_snapshot


def build_cache_key(
    waypoints: list[Waypoint],
    provider_name: str,
    provider_version: str,
    map_checksum: str,
    truck: TruckRoutingConfig,
    routing_options: dict[str, object] | None = None,
    normalization_version: str = "2",
) -> str:
    payload = {
        "waypoints": [point.model_dump(mode="json") for point in waypoints],
        "provider": provider_name,
        "provider_version": provider_version,
        "map_checksum": map_checksum,
        "truck": truck.model_dump(mode="json"),
        "routing_options": routing_options or {},
        "normalization_version": normalization_version,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RouteSnapshotCache:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        if len(key) != 64:
            raise ValueError("cache key must be a 64-character SHA-256 digest")
        return self.directory / f"{key}.json"

    def get(self, key: str) -> RouteSnapshot | None:
        path = self.path_for(key)
        if not path.exists():
            return None
        try:
            snapshot = TypeAdapter(RouteSnapshot).validate_json(path.read_bytes())
            if not validate_snapshot(snapshot):
                path.unlink(missing_ok=True)
                return None
            return snapshot
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            return None

    def put(self, key: str, snapshot: RouteSnapshot) -> Path:
        if not validate_snapshot(snapshot):
            raise ValueError("Refusing to cache an invalid route snapshot")
        path = self.path_for(key)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{key}.",
            suffix=".tmp",
            dir=self.directory,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(
                    snapshot.model_dump(mode="json"),
                    handle,
                    sort_keys=True,
                    ensure_ascii=False,
                )
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, path)
        except Exception:
            Path(temporary_name).unlink(missing_ok=True)
            raise
        return path

    def size_bytes(self) -> int:
        return sum(path.stat().st_size for path in self.directory.glob("*.json") if path.is_file())
