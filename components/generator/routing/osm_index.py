import json
import sqlite3
from pathlib import Path
from typing import Iterable

import osmium


WANTED_TAGS = (
    "highway",
    "maxspeed",
    "maxspeed:hgv",
    "maxspeed:conditional",
    "lanes",
    "oneway",
    "dual_carriageway",
    "junction",
    "surface",
    "access",
    "hgv",
    "motor_vehicle",
    "maxweight",
    "maxheight",
    "maxwidth",
    "maxlength",
    "maxaxleload",
    "name",
    "ref",
)


class _WayCollector(osmium.SimpleHandler):
    def __init__(self, wanted_ids: set[int], connection: sqlite3.Connection) -> None:
        super().__init__()
        self.wanted_ids = wanted_ids
        self.connection = connection

    def way(self, way: osmium.osm.Way) -> None:
        if way.id not in self.wanted_ids:
            return
        tags = {name: way.tags[name] for name in WANTED_TAGS if name in way.tags}
        self.connection.execute(
            "INSERT OR REPLACE INTO way_tags(way_id, tags_json) VALUES (?, ?)",
            (way.id, json.dumps(tags, sort_keys=True, ensure_ascii=False)),
        )


class OSMWayIndex:
    def __init__(self, index_path: str | Path) -> None:
        self.index_path = Path(index_path)
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.index_path)
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS way_tags "
            "(way_id INTEGER PRIMARY KEY, tags_json TEXT NOT NULL)"
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def get_many(self, way_ids: Iterable[int]) -> dict[int, dict[str, str]]:
        unique_ids = sorted(set(way_ids))
        if not unique_ids:
            return {}
        placeholders = ",".join("?" for _ in unique_ids)
        rows = self.connection.execute(
            f"SELECT way_id, tags_json FROM way_tags WHERE way_id IN ({placeholders})",
            unique_ids,
        ).fetchall()
        return {int(way_id): json.loads(tags_json) for way_id, tags_json in rows}

    def build_missing(self, pbf_path: str | Path, way_ids: Iterable[int]) -> dict[int, dict[str, str]]:
        way_ids = set(way_ids)
        existing = self.get_many(way_ids)
        missing = way_ids - set(existing)
        if missing:
            collector = _WayCollector(missing, self.connection)
            collector.apply_file(str(pbf_path), locations=False)
            self.connection.commit()
            existing = self.get_many(way_ids)
        return existing
