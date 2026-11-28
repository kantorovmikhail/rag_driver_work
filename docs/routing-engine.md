# Routing Engine

## Provider

Valhalla 3.9.3 is the initial routing provider. It runs in the `routing`
Docker Compose service on internal port 8002. A localhost port is optional.

## Map data

The default PBF is the Kazakhstan extract from Geofabrik:

`https://download.geofabrik.de/asia/kazakhstan/kazakhstan-latest.osm.pbf`

The routing container stores the PBF and SHA-256 checksum in
`rag_track_rag_routing_map`, graph tiles in `rag_track_rag_routing_tiles`, and
cache data in `rag_track_rag_route_cache`. It downloads only when the PBF volume
is empty and rebuilds tiles only when the PBF checksum changes or a graph
checksum is absent.

## Truck routing

Defaults are a 40-tonne gross vehicle weight, 4.0 m height, 2.55 m width,
18.75 m length, and 11.5-tonne axle load. These are routing assumptions, not
legal truck-access guarantees.

## Route snapshots

The formal contract is
`contracts/schemas/route-snapshot.schema.json`. Snapshots contain provider
metadata, truck configuration, geometry, cumulative distances, route legs,
road segments, provenance, validation results, and a content checksum.

## Predefined routes

The module implements short, southern, northern, western, and full-Kazakhstan
route configurations. Waypoints are repeated in the requested sequence.

## Edge attribute enrichment

Each GPS enrichment trace is sent to `/trace_attributes` using the exact
encoded observation geometry and `shape_match=map_snap`. `map_snap` is used
because it supplies the `edges` and `matched_points` arrays needed to associate
input observations with returned road edges. A trace is not accepted as matched
when `matched_points` is missing or when the matched edge and snap distance
evidence is insufficient.

Route legs longer than 400 km are split into bounded trace chunks to stay below
Valhalla limits. Trace edge
`begin_shape_index`/`end_shape_index` values are mapped to the original route
geometry and chunk boundaries are validated.

Road edges carry provider road class, OSM way ID, lane count, surface, toll,
bridge, tunnel, speed, and, where available, explicit speed limit. Maneuver
entries are no longer used as road segments.

The local PyOsmium index stores relevant OSM way tags in SQLite. It reads the
existing Kazakhstan PBF only for way IDs returned by Valhalla. Configure
`OSM_PBF_PATH` and `OSM_WAY_INDEX_PATH` for enrichment.

## Simulation speed policy

The future simulation engine can use the project defaults:

- Motorway: 90 km/h
- Divided road: 80 km/h
- Other road: 70 km/h
- Urban: 50 km/h

Unknown classifications use a configurable 50 km/h fallback. Explicit provider
or OSM speed limits may constrain this assumption but are separate from
provider routing speeds.

## Cache and exports

Cache keys include ordered waypoints, provider identity and version, map
checksum, truck configuration, routing options, and normalization version.
Snapshot JSON, GeoJSON, and Folium HTML exports are written without fabricating
geometry. Folium may require internet access for map tiles even when routing is
local.

## OpenStreetMap attribution

Map data is provided by the OpenStreetMap contributors and distributed by
Geofabrik under the ODbL 1.0 terms. Copyright and licensing:
https://www.openstreetmap.org/copyright
