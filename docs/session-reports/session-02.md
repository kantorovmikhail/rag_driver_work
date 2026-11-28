# Session 02 - Routing Engine

## Summary

Implemented a reusable Generator routing module, normalized Pydantic route
models, persistent filesystem caching, JSON/GeoJSON/Folium exports, and local
Valhalla infrastructure. A real Astana-to-Karaganda truck route was built and
reloaded from cache.

## Architecture decisions

- Valhalla remains behind a provider interface.
- Cache keys include map checksum and truck/routing parameters.
- Snapshots are immutable and carry a checksum.
- Straight-line fallback is prohibited.
- Core and PostgreSQL behavior is unchanged.

## Created and modified files

Created:

- `components/generator/routing/*`
- `components/generator/tests/routing/*`
- `components/generator/docker/valhalla-init.sh`
- `contracts/schemas/route-snapshot.schema.json`
- `docs/routing-engine.md`
- `docs/decisions/ADR-006-valhalla-routing-engine.md`
- `docs/session-reports/session-02.md`
- `docs/exports/short.json`
- `docs/exports/short.geojson`
- `docs/exports/short.html`

Modified:

- `docker-compose.yml`
- `.env.example`
- `components/generator/README.md`
- `components/generator/pyproject.toml`
- `docs/deployment.md`
- `README.md`

## Selected routing infrastructure

- Valhalla: `3.9.3`
- Docker image: `ghcr.io/valhalla/valhalla:3.9.3`
- AMD64 platform digest:
  `sha256:09474155aa81dbda1b6bfa7bd32917040dcdf5c7a9a9a6322915fe4703ae19c2`
- Diagnostic host port: `127.0.0.1:8002`
- Internal port: `8002`

## Map data

- Source:
  `https://download.geofabrik.de/asia/kazakhstan/kazakhstan-latest.osm.pbf`
- PBF size: `226906056` bytes (`216 MiB`)
- PBF SHA-256:
  `e7c331769d7d17ff7ecc1d6aa6033a6d6b2e592cbedc059bfc9e60659364aa21`
- Graph tile volume: `297 MB`
- Map volume: `217 MB`

## Docker execution

- Docker Compose configuration passed.
- PostgreSQL remained healthy and Core remained healthy on its existing
  temporary host port `18080`.
- Routing graph build completed and the service became healthy.
- Restarting routing reused the graph; `/status` reported the same
  `tileset_last_modified` value and Valhalla `3.9.3`.
- Live resource usage: routing `27.63%` CPU and `277.2 MiB` memory;
  PostgreSQL `7.14%` CPU and `44.59 MiB` memory.

## Test results

- Unit suite: `12 passed`.
- Actual routing integration: passed for service readiness and
  Astana-to-Karaganda truck routing.
- Cache reuse: passed; the second short-route build came from cache.
- Snapshot midpoint lookup: passed.
- Full route integration: not complete; Valhalla reported error 442
  "No path could be found for input" for leg 14:
  `Atyrau -> Aktau`.

## Short route verification

- Provider-reported distance: `215.238 km`
- Snapshot distance: `215327.0306 m`
- Route legs: `1`
- Geometry points: `1208`
- Road segments: `17`
- Provider estimated duration: `7970.813 s`
- Cache key:
  `e0191ed727a95f4d3588ff9b5d293fdd0f818f25d3a5c8fdc164af8ab4ab3aa7`

Road maneuvers in the real response did not provide normalized road-class or
explicit speed-limit attributes, so the snapshot reports unknown coverage.

## Full Kazakhstan route verification

- Construction stopped on leg 14, `Atyrau -> Aktau`.
- Waypoints after the failure were not skipped.
- No fabricated geometry was added.
- Aggregate metrics for a complete route were therefore not claimed.

## Exports

- `docs/exports/short.json`
- `docs/exports/short.geojson`
- `docs/exports/short.html`

## Remaining limitations

- Valhalla did not provide useful road class or explicit speed limit values for
  the verified short route.
- Urban and divided-road provenance remains unknown.
- The Atyrau-Aktau leg requires further route data or provider diagnosis.
- Container cache volume size was 4 KB for the workspace CLI cache because the
  CLI cache was run with a workspace-local cache directory.

## Session 03 consumption contract

Session 03 should consume `RouteSnapshot` objects or reload JSON via
`RouteSnapshotCache`/`load_snapshot`. Use `cumulative_distances_meters` and
`lookup_route_position(...)` instead of interpreting Valhalla response data.
