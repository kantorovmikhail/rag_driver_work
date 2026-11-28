# ADR-006: Valhalla Routing Engine

## Status

Accepted.

## Context

The routing implementation requires real automobile and truck roads, route
geometry, road attributes, local operation, and configurable provider behavior.

## Decision

Use Valhalla 3.9.3 pinned by the amd64 platform digest
`sha256:09474155aa81dbda1b6bfa7bd32917040dcdf5c7a9a9a6322915fe4703ae19c2`.
The project wraps Valhalla behind `RoutingProvider` and normalizes provider
responses into immutable route snapshots.

## Consequences

- Kazakhstan OSM data is downloaded and reused by named Docker volumes.
- Truck parameters use Valhalla truck costing and are recorded in snapshots.
- Provider-specific attributes remain nullable when Valhalla does not return
  them.
- The provider does not provide straight-line fallback or passenger-car fallback.
