# Session 02.1 - Routing Diagnostics and Road Attribute Enrichment

## Summary

Implemented real Valhalla `/trace_attributes` edge extraction, bounded
400-km trace chunks, geometry-alignment validation, and local OSM way-tag
enrichment through PyOsmium/SQLite.

The missing-road-attribute defect was reproduced and fixed: `/route`
maneuvers are navigation instructions, not a reliable edge attribute source.
The short route now contains 537 Valhalla edge segments instead of 17
maneuver-derived segments.

The western and full routes remain unavailable under the approved 40-tonne,
11.5-tonne-axle truck configuration because Valhalla 3.9.3 returns error 442
for the Atyrau -> Aktau leg.

## Root cause: missing attributes

The previous implementation read `maneuvers[].road_class` and street names.
Valhalla's route response does not provide complete edge and explicit
speed-limit coverage. `/trace_attributes` returns 537 edges for the short route
and exposes `way_id`, `road_class`, `names`, `length`, `speed`,
`speed_limit`, `lane_count`, `surface`, `use`, `density`, `bridge`, `tunnel`,
and `toll`.

The `truck_speed` attribute was not present in the installed response.
The exact trace shape and edge shape indices were validated against the route
geometry. Southern long-leg traces were split into bounded 400-km chunks.

## OSM enrichment

The existing PBF was copied from the routing volume for runtime enrichment.
It has the same SHA-256 as the graph source:
`e7c331769d7d17ff7ecc1d6aa6033a6d6b2e592cbedc059bfc9e60659364aa21`.

The PBF is 226906056 bytes (216 MiB). The SQLite way-tag index used for
short-route enrichment is 36 KB. The route cache snapshot is 1.3 MB.

Extracted tags include highway, maxspeed, maxspeed:hgv,
maxspeed:conditional, lanes, oneway, dual_carriageway, junction, surface,
access, hgv, motor_vehicle, maxweight, maxheight, maxwidth, maxlength,
maxaxleload, name, and ref.

## Road classification

- MOTORWAY: explicit motorway provider or OSM highway class.
- DIVIDED_ROAD: explicit `dual_carriageway=yes`, not lane count or one-way alone.
- URBAN: OSM residential/living-street/service evidence.
- OTHER_ROAD: provider functional class without confirmed divider or urban evidence.
- UNKNOWN: insufficient evidence.

Urban and divided-road decisions remain distinguishable from provider density.
Provider density is retained but is not used as proof of an urban area.

## Simulation speed

Simulation limits remain 90/80/70/50 km/h for motorway/divided/other/urban.
Unknown class uses a 50 km/h fallback marked `SIMULATION_DEFAULT`.
Lower explicit HGV/general OSM tags constrain the simulation limit when they
are reliable. Provider routing speed remains separate and is not presented as
a legal limit.

## Atyrau-Aktau diagnostics

Approved configuration:

- gross weight: 40 tonnes
- height: 4.0 m
- width: 2.55 m
- length: 18.75 m
- axle load: 11.5 tonnes

Actual endpoint coordinates:

- Atyrau: 47.1070, 51.8840
- Aktau: 43.6354, 51.1698

`/locate` found nearby edges for both endpoints. The closest reported
snapping distance was 5.0 m at Atyrau and 7.4 m at Aktau. Both showed reach
values in the diagnostic response.

Results:

- passenger costing: route succeeds, 904.376 km
- default truck costing: route succeeds, 904.376 km
- individual weight 18/20/30/40 tonnes: succeeds
- dimensions 4.0 m height, 2.55 m width, 18.75 m length: succeeds
- axle load 11.5 tonnes: fails error 442
- axle loads above 10 tonnes: fail in isolation
- axle load 10 tonnes and below: succeeds

Reverse Aktau -> Atyrau with the approved configuration also fails; passenger
and default truck directions succeed.

The established root is axle-load restriction incompatibility on the
available graph for the 11.5-tonne axle setting. The exact underlying
maxaxleload OSM restriction is not independently proven by PBF tag enrichment
for this route, so the full cause remains partially unresolved.

The normal provider configuration was not changed. No passenger fallback or
straight-line geometry was accepted for truck snapshots.

## Intermediate legs

- Atyrau -> Beyneu, approved truck: 438.242 km
- Beyneu -> Shetpe, approved 40-t truck: error 442
- Beyneu -> Shetpe, default truck: 406.211 km
- Shetpe -> Aktau, approved truck: 198.868 km
- Aktau -> Atyrau, approved truck: error 442

These diagnostics show that truck restriction behavior is leg/configuration
specific, not merely endpoint snapping.

## Representative routes

### Short: Astana -> Karaganda

- total distance: 215327.031 m
- legs: 1
- geometry points: 1208
- road segments: 537
- road-class known: 100%
- explicit OSM speed limit: 97.353%
- simulation speed: 100%
- urban: 0.049%
- divided road: 18.917%
- unknown road class: 0%

### Northern: Astana -> Kostanay -> Petropavlovsk -> Astana

- total distance: 1788082.488 m
- legs: 3
- geometry points: 5611
- road segments: 2194
- road-class known: 99.995%
- explicit OSM speed limit: 55.232%
- simulation speed: 99.996%
- urban: 0.053%
- divided road: 3.103%
- unknown: 0.0001%

### Southern: Astana -> ... -> Astana

- total distance: 4302548.953 m
- legs: 8
- geometry points: 15819
- road segments: 5039
- road-class known: 99.962%
- explicit OSM speed limit: 66.152%
- simulation speed: 99.991%
- urban: 0.017%
- divided road: 40.059%
- unknown: 0.029%

### Western and full Kazakhstan

Western was attempted with the approved truck configuration and stopped at
leg 3, `Atyrau -> Aktau`, error 442.

Full Kazakhstan was attempted and stopped at leg 14,
`Atyrau -> Aktau`, error 442.

No western/full snapshot or fabricated geometry was exported.

## Cache and schema

Snapshot normalization version increased from 1 to 2 and snapshot schema
from 1.0 to 1.1. Cache keys include normalization version 2.
The old short snapshot cache was invalidated.

The enriched short snapshot validated against
`contracts/schemas/route-snapshot.schema.json`.

## Tests

- Unit suite: 16 passed.
- Real Valhalla integration: 1 passed.
- `/trace_attributes` Astana -> Karaganda: 537 edges.
- Trace shape and route geometry: start/end validated.
- Cache reuse: enriched short snapshot served from cache.
- Formal snapshot schema: passed.
- Docker Compose/Core/routing readiness: passed.
- Northern: passed.
- Southern: passed with 400-km trace chunks.
- Western: failed on approved truck axle-load/road restrictions.
- Full: failed at leg 14.

## Exports

- `docs/exports/short-enriched.json`
- `docs/exports/short-enriched.geojson`
- `docs/exports/short-enriched.html`
- `docs/exports/northern.json`
- `docs/exports/northern.geojson`
- `docs/exports/northern.html`
- `docs/exports/southern.json`
- `docs/exports/southern.geojson`
- `docs/exports/southern.html`

## Remaining limitations

- The exact OSM restriction responsible for 11.5-tonne axle routing could not
  be proven per-way without a complete local way-index diagnostic.
- Valhalla does not expose `truck_speed` in the tested responses.
- OSM settlement boundaries are not used; urban values remain heuristic.
- No western/full snapshot is claimed successful.

## GPS Simulation readiness

The short, northern, and southern route snapshots are suitable for Session 03.
Route geometry lookup, immutable checksums, cumulative distances, edge
attributes, and explicit/simulation speed provenance are available.
Western and full routes remain unavailable with the approved truck
configuration until the route restriction issue is resolved or the route
configuration is explicitly changed.
