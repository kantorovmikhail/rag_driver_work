# Geographic Enrichment

## Provider

The Analyzer uses local Valhalla `trace_attributes` matching with
`shape_match=map_snap` and costing mode `auto`. This strategy was selected
because the bounded live response provides both `edges` and `matched_points`,
which are required to associate observations with road edges.

An incomplete response containing edges without `matched_points` is a provider
warning, not a geographic match. HTTP 400 responses, missing arrays, malformed
points, and unmatched observations remain explicit geographic warnings.

## OSM enrichment

PyOsmium reads the existing Kazakhstan PBF to fill missing way tags in the
existing SQLite way-tag cache. The Analyzer runtime image provides
`libexpat1`, which supplies `libexpat.so.1` to PyOsmium.

Road names and references come only from Valhalla edge names or existing OSM
tags. An explicit speed limit comes only from an OSM `maxspeed` or
`maxspeed:hgv` tag. Missing tags remain unknown; Valhalla modeled speed or
speed-limit values are not substituted for explicit OSM evidence.

Settlement names come only from existing OSM settlement nodes or administrative
boundaries. Settlement proximity is distinct from an inferred city visit.

## Possible speeding

The possible-speeding detector requires a reliable matched interval, an explicit
applicable OSM limit, a GPS-derived displacement estimate, and the existing
consecutive-intersection threshold. The result remains an analytical inference
and not a verified legal violation.

Intervals marked unreliable by Analyzer are excluded before geographic matching
and possible-speeding detection. They do not become speeding evidence merely
because they have a high raw displacement estimate.
