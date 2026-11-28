# GPS Track RAG Assistant

An educational retrieval-augmented generation (RAG) demonstration over
synthetic truck GPS histories. It turns observations into analytical events and
versioned evidence documents, indexes their embeddings, and answers questions
with sources and evidence limitations. It is not a compliance or legal
speeding assessment.

The independent services are Core (test lifecycle and jobs), Generator (GPS
simulation), Analyzer (events and semantic documents), RAG (embeddings,
retrieval and answers), PostgreSQL/pgvector and Valhalla routing. Evaluation
is future work. See the [assignment report](docs/assignment/rag-assignment.md)
for diagrams, examples, results and limitations, and the
[demo video script](docs/assignment/demo-video-script.md). **Demo video: to be
recorded and linked by the owner.**

## Architecture

```mermaid
flowchart LR
    UI[Web UI] --> Core[Core]
    UI --> Generator[Generator]
    UI --> Analyzer[Analyzer]
    UI --> RAG[RAG]
    Core --> DB[(PostgreSQL / pgvector)]
    Generator --> Core
    Generator --> DB
    Generator --> Map[Valhalla / OSM]
    Analyzer --> Core
    Analyzer --> DB
    Analyzer --> Map
    RAG --> Core
    RAG --> Analyzer
    RAG --> DB
    RAG --> OpenAI[OpenAI embeddings and LLM]
```

## Quick start

1. Prepare Docker, the geographic data and local `.env` as described below.
2. Run `docker compose -p rag-track-rag up -d --build` from this directory.
3. Open Core at `http://127.0.0.1:18080`. For a new environment, follow the
   generation, analysis and indexing steps below; for an existing ready
   collection, go directly to RAG at `http://127.0.0.1:18083`.
4. Ask a question and inspect its sources and limitations. Indexing and
   semantic answers use paid provider requests.

## Stack and prerequisites

- Docker with Compose, sufficient disk and memory for the Kazakhstan OSM map
  and Valhalla tiles, and free configured localhost ports.
- Python 3.12 and a virtual environment with the component dependencies and
  pytest for local tests. Component manifests are in
  [Core](components/core/pyproject.toml),
  [Generator](components/generator/pyproject.toml),
  [Analyzer](components/analyzer/pyproject.toml) and
  [RAG](components/rag/pyproject.toml).
- Initial image builds and map preparation require network access. RAG image
  builds prepare hash-verified tokenizer dictionaries for offline runtime.
  Geographic enrichment also needs the Kazakhstan PBF, the mounted local
  OSM way-tag SQLite index and a working Valhalla service; see
  [geographic enrichment](docs/geographic-enrichment.md) and
  [routing](docs/routing-engine.md). Missing optional geographic inputs can
  reduce coverage.
- Embedding ingestion and semantic LLM answers require a separately billed
  OpenAI API key and network access. Merely checking service health does not
  invoke OpenAI. Never commit credentials or private GPS histories.

## Configuration and start

From the project directory, create configuration only if it does not exist:

```bash
test -f .env || cp .env.example .env
```

In the local `.env`, replace example PostgreSQL and runtime passwords with
private values and set `OPENAI_API_KEY` only when provider calls are intended.
Use the configured host ports; check for conflicts rather than changing them
automatically. Never overwrite an existing `.env`. The example values and
available settings are documented in [.env.example](.env.example).

```bash
docker compose -p rag-track-rag config -q
docker compose -p rag-track-rag up -d --build
docker compose -p rag-track-rag ps
```

Default interfaces are Core `http://127.0.0.1:18080`, Generator
`http://127.0.0.1:18081`, Analyzer `http://127.0.0.1:18082`, and RAG
`http://127.0.0.1:18083`; Valhalla uses localhost port `8002`. PostgreSQL is
internal. Actual ports can differ if explicitly configured in `.env`.

The startup command creates or updates containers. Before replacing a running
environment, check active jobs and leases, container ownership and configured
ports, and preserve the existing named volumes. Do not remove volumes or
unrelated projects. See [deployment](docs/deployment.md).

## Walk through the application

1. In Core, use **Create test environment** and **Create test**.
2. In Generator, select the environment, **Route** and **Publication mode**,
   configure the simulation and use **Validate and start**. Wait for successful
   publication; do not overwrite an existing dataset unintentionally.
3. In Analyzer, select the ready environment, a **Semantic chunking strategy**
   and optionally **Enable optional Valhalla/OSM enrichment**; choose
   **Start analysis** and wait for a published collection.
4. On RAG's **Embedding indexes** page, select that environment and use
   **Create vector index** for the current published collection. This makes
   paid embedding requests; wait for a compatible ready index.
5. On **RAG Assistant**, select the dataset and **Open dataset**, enter a
   question, and choose **Ask Assistant**. The default **Semantic search
   (recommended)** mode uses a query embedding and LLM. Under **Advanced
   settings**, choose a collection and index when needed; inspect **Sources**
   and **How this answer was generated**. Supported deterministic calculations
   are a separate advanced mode.

Existing demo datasets and indexes reside in persistent local volumes; they are
not guaranteed to accompany a fresh checkout. To demonstrate an existing ready
collection, skip generation, analysis and indexing.

## FINAL_DEMO reference configuration and results

The recorded revision 1 used Generator simulation `1.2.0`, predefined
`southern` route, `REPLACE` publication, seed `20260105`, ten drivers, start
`2026-01-04T19:00:00Z`, timezone `Asia/Almaty`, 60-second GPS sampling and
`END_OF_ROUTE`. The default driving profile was `MODERATE`; random profile
probabilities were CALM 30%, MODERATE 50% and AGGRESSIVE 20%. Recorded driver
overrides, in zero-based order, were CALM, MODERATE, MODERATE, MODERATE,
AGGRESSIVE, MODERATE, MODERATE, CALM, MODERATE, MODERATE.

Horizontal position error was 5 m with stationary variation enabled. GPS
failure frequency was 0 per driving hour (configured duration 300–900 s);
speeding injection frequency was also 0 (configured magnitude 10 km/h,
duration 300–900 s). Simulated urban/other/divided/motorway limits were
50/70/80/90 km/h. The truck configuration was 40 tonnes gross, 11.5 tonnes
axle load, 4.0 m high, 2.55 m wide and 18.75 m long.

The recorded driving/rest policy used 270 minutes maximum continuous driving,
45 minutes minimum break, 540/600 minutes standard/extended daily driving,
two extended days per week, 3,360 minutes weekly and 5,400 minutes two-week
driving, 660 minutes daily rest, 2,700 minutes weekly rest and 1,440 minutes
reduced weekly rest. Reduced weekly rest and split-break/daily-rest options
were disabled. The recorded route snapshot checksum was
`92028edbbce06551b103ce33e5e607b7a37375902da6b511fc58282aa3b48983`.
Exact reproduction requires the same route snapshot, compatible simulation
version and inputs; a newly built OSM route may differ. Use a new environment,
not the existing dataset, for any future reproduction.

Analyzer published 1,404 `hierarchical-enriched 1.0.0` documents and a READY
index with 1,404 vectors. No possible-speeding event documents were detected;
this is not evidence of compliance. Geographic map-match coverage was 32.09%
of eligible intervals, with explicit OSM limits for 64.19% of matched
intervals. See the [assignment report](docs/assignment/rag-assignment.md) for
measurement scope and limitations.

## Tests

For a new local Python 3.12 environment, install the component test extras
declared in their manifests:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install './components/core[test]' './components/generator[test]' './components/analyzer[test,geography]' './components/rag[test]'
```

The install requires access to the configured Python package index and build
dependencies. These commands use the actual project manifests and extras;
fresh-environment installation was not verified during final documentation
correction because build-dependency preparation did not complete. Component
packages share names such as `app`; use the per-command `PYTHONPATH` below to
select the intended source tree.

Run tests with dependencies installed:

```bash
PYTHONPATH=components/core .venv/bin/python -m pytest -q components/core/tests
PYTHONPATH=components/generator .venv/bin/python -m pytest -q components/generator/tests
PYTHONPATH=components/analyzer .venv/bin/python -m pytest -q components/analyzer/tests
OPENAI_API_KEY='' PYTHONPATH=components/rag .venv/bin/python -m pytest -q components/rag/tests
```

Some Core PostgreSQL integration tests require `TEST_DATABASE_URL`; some
Generator integration tests require services and routing. Read each suite's
output for skips. RAG tests use mocked providers; an empty key prevents use of
local credentials. Do not point integration tests at valuable production data.

## Further documentation

- [Architecture](docs/architecture.md) and
  [component boundaries](docs/component-boundaries.md)
- [GPS analysis](docs/gps-analysis-engine.md),
  [semantic chunking](docs/semantic-chunking.md),
  [retrieval](docs/semantic-retrieval.md) and
  [embedding ingestion](docs/embedding-integration.md)
- [API contracts](contracts/api/) and [database contracts](contracts/database/)
- [Implementation plan](docs/implementation-plan.md) and
  [acceptance criteria](docs/acceptance-criteria.md)
