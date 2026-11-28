# Docker Deployment

## Current Compose project

Use the established Compose project identity `rag-track-rag`. The project runs
PostgreSQL with pgvector, Core, Generator, Analyzer, RAG, and Valhalla routing.

Host bindings are:

- Core: `127.0.0.1:18080` -> container port `8080`.
- Generator: `127.0.0.1:18081` -> container port `8081`.
- Routing: `127.0.0.1:8002` -> container port `8002`.
- Analyzer: `127.0.0.1:18082` -> container port `8082`.
- RAG: `127.0.0.1:18083` -> container port `8083`.
- Evaluation remains reserved for port `18084`.

PostgreSQL remains internal-only and has no published host port. Preserve the
existing `.env` and credentials. Do not select alternate ports automatically.

Persistent named volumes:

- `rag_track_rag_postgres_data`
- `rag_track_rag_route_cache`
- `rag_track_rag_generator_staging`
- `rag_track_rag_analyzer_cache`
- `rag_track_rag_routing_map`
- `rag_track_rag_routing_tiles`

The map and Valhalla tile volumes are reused across rebuilds. Do not clear them
or redownload valid map data.

## Start and readiness

Do not overwrite an existing `.env`. For a new local checkout only:

```bash
cp .env.example .env
# Configure local credentials and required ports before first startup.
```

Start the application:

```bash
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:18080/health/ready
curl -fsS http://127.0.0.1:18081/health/ready
curl -fsS http://127.0.0.1:18082/health/ready
curl -fsS http://127.0.0.1:18083/health/ready
curl -fsS http://127.0.0.1:8002/status
```

Core readiness includes PostgreSQL and migrations; Generator readiness checks
Core, the database, and routing. Analyzer readiness requires Core and its
restricted database login. Missing optional Valhalla/OSM inputs are reported as
degraded geographic enrichment rather than a database/readiness failure. The
PBF and shared way-tag index are mounted read-only; Analyzer writes its own
enrichment cache to `rag_track_rag_analyzer_cache`. RAG readiness verifies
PostgreSQL/pgvector and reports provider-credential status without making an
OpenAI request. Set distinct private `ANALYZER_DB_PASSWORD` and
`RAG_DB_PASSWORD` values in local `.env`; Core and their restricted runtime
services receive the corresponding values. `OPENAI_API_KEY` is optional and is
needed only for paid embedding requests. PostgreSQL remains internal. Never
commit the local `.env`.

## Clean application rebuild

Before stopping containers, check that no active generation job or valid
test-lock lease will be interrupted. Verify the Compose project labels and
preserve any relevant diagnostics. Then, for the current project only:

```bash
docker compose down --remove-orphans
docker compose config --quiet
docker compose up -d --build --force-recreate --remove-orphans
docker compose ps
```

This reuses the named volumes, preserves database contents, and does not
rebuild map data unless the routing image or its configuration requires it.
After rebuilding, verify application image IDs, expected ports, all service
health checks, and existing dataset/job records.

Analyzer UI/API: http://127.0.0.1:18082/ and
http://127.0.0.1:18082/docs. RAG embedding UI, retrieval inspection, and API
are available at http://127.0.0.1:18083/, http://127.0.0.1:18083/retrieval,
and http://127.0.0.1:18083/docs. A focused application rebuild after source
changes is `docker compose up -d --build core analyzer rag`; the full
integration procedure above remains required before replacing the running
project.

Never use `docker compose down -v`, `docker system prune`, `docker volume
prune`, or commands that stop unrelated Docker projects. Keep the project
running after an integration deployment.

The Analyzer dashboard exposes `hierarchical-baseline 1.0.0` and
`hierarchical-enriched 1.0.0` semantic chunking choices. Baseline remains the
default. Enabling the enriched choice affects only a subsequently created
Analyzer run/corpus; it does not rewrite or invalidate existing corpora,
documents, vectors, or indexes.

## GPS track rendering

The Core GPS Tracks view renders raw GPS points locally using SVG and does not
load third-party map tiles. It therefore has no external tile connectivity
requirement. This does not change Valhalla's own map-data download requirements
for first-time routing setup.
