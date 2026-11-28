import json
import re
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from components.shared.driver_identity import (
    assign_synthetic_names,
    format_driver_code,
)

from .config import settings
from .database import engine, SessionLocal


SCHEMA_RE = re.compile(r"^test_[0-9a-f]{32}$")


def utcnow():
    return datetime.now(timezone.utc)


TEST_TRANSITIONS = {
    "CREATING": {"EMPTY", "FAILED"},
    "EMPTY": {"READY", "FAILED", "DELETING"},
    "READY": {"DELETING", "FAILED"},
    "DELETING": set(),
    "FAILED": {"CREATING", "DELETING"},
}

JOB_TRANSITIONS = {
    "PENDING": {"RUNNING", "CANCELLING", "FAILED", "CANCELLED"},
    "RUNNING": {"CANCELLING", "COMPLETED", "FAILED", "CANCELLED"},
    "CANCELLING": {"CANCELLED", "FAILED"},
    "COMPLETED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}


def validate_test_transition(current, target):
    if target not in TEST_TRANSITIONS.get(current, set()):
        raise ValueError(f"Invalid test transition: {current} -> {target}")


def validate_job_transition(current, target):
    if target not in JOB_TRANSITIONS.get(current, set()):
        raise ValueError(f"Invalid job transition: {current} -> {target}")


def validate_dataset_revision(current, target):
    if not isinstance(current, int) or not isinstance(target, int):
        raise ValueError("Dataset revisions must be integers")
    if target != current + 1:
        raise ValueError("A successful publication increments the revision exactly once")


def schema_name(test_id) -> str:
    value = str(test_id).replace("-", "").lower()
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("test_id must be a UUID")
    return f"test_{value}"


def run_core_migrations():
    root = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(root / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(alembic_cfg, "head")


def install_roles(conn):
    roles = ("core_admin", "generator", "analyzer", "rag", "evaluation")
    for role in roles:
        exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}).scalar()
        if not exists:
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
    conn.execute(text("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))
    conn.execute(text("REVOKE ALL ON DATABASE " + '\"' + str(engine.url.database) + '\"' + " FROM PUBLIC"))
    conn.execute(text("GRANT USAGE ON SCHEMA core TO generator, analyzer, rag, evaluation"))
    runtime_password = os.getenv("GENERATOR_DB_PASSWORD", "generator-runtime")
    escaped_password = runtime_password.replace("'", "''")
    conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'generator_runtime') THEN
                EXECUTE 'CREATE ROLE generator_runtime LOGIN';
            ELSE
                EXECUTE 'ALTER ROLE generator_runtime LOGIN';
            END IF;
        END $$;
    """))
    conn.execute(text("ALTER ROLE generator_runtime PASSWORD '" + escaped_password + "'"))
    conn.execute(text("REVOKE ALL ON DATABASE " + '\"' + str(engine.url.database) + '\"' + " FROM generator_runtime"))
    conn.execute(text("GRANT CONNECT ON DATABASE " + '\"' + str(engine.url.database) + '\"' + " TO generator_runtime"))
    conn.execute(text("REVOKE ALL ON SCHEMA core FROM generator_runtime"))
    analyzer_password = settings.analyzer_db_password
    if not analyzer_password or analyzer_password == "replace-analyzer-runtime-password":
        raise RuntimeError("Set a private ANALYZER_DB_PASSWORD before initializing Core.")
    escaped_analyzer_password = analyzer_password.replace("'", "''")
    conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analyzer_runtime') THEN
                EXECUTE 'CREATE ROLE analyzer_runtime LOGIN';
            ELSE
                EXECUTE 'ALTER ROLE analyzer_runtime LOGIN';
            END IF;
        END $$;
    """))
    conn.execute(text(
        "ALTER ROLE analyzer_runtime PASSWORD '" + escaped_analyzer_password + "'"
    ))
    conn.execute(text(
        "REVOKE ALL ON DATABASE " + '\"' + str(engine.url.database) + '\"'
        + " FROM analyzer_runtime"
    ))
    conn.execute(text(
        "GRANT CONNECT ON DATABASE " + '\"' + str(engine.url.database) + '\"'
        + " TO analyzer_runtime"
    ))
    conn.execute(text("REVOKE ALL ON SCHEMA core FROM analyzer_runtime"))
    conn.execute(text("GRANT analyzer TO analyzer_runtime"))
    rag_password = settings.rag_db_password
    if rag_password:
        if rag_password == "replace-rag-runtime-password":
            raise RuntimeError("Set a private RAG_DB_PASSWORD before initializing Core.")
        escaped_rag_password = rag_password.replace("'", "''")
        conn.execute(text("""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rag_runtime') THEN
                    EXECUTE 'CREATE ROLE rag_runtime LOGIN';
                ELSE
                    EXECUTE 'ALTER ROLE rag_runtime LOGIN';
                END IF;
            END $$;
        """))
        conn.execute(text(
            "ALTER ROLE rag_runtime PASSWORD '" + escaped_rag_password + "'"
        ))
        conn.execute(text(
            "REVOKE ALL ON DATABASE " + '\"' + str(engine.url.database) + '\"'
            + " FROM rag_runtime"
        ))
        conn.execute(text(
            "GRANT CONNECT ON DATABASE " + '\"' + str(engine.url.database) + '\"'
            + " TO rag_runtime"
        ))
        conn.execute(text("REVOKE ALL ON SCHEMA core FROM rag_runtime"))
        conn.execute(text("GRANT rag TO rag_runtime"))


def migrate_test_schema(conn, test_id):
    name = schema_name(test_id)
    if not SCHEMA_RE.fullmatch(name):
        raise ValueError("invalid test schema name")
    conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{name}"'))
    conn.execute(text(f'CREATE TABLE IF NOT EXISTS "{name}".schema_migrations (version VARCHAR(32) PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())'))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".users (
            id UUID PRIMARY KEY,
            display_name VARCHAR(100) NOT NULL,
            first_name VARCHAR(100),
            last_name VARCHAR(100),
            driver_code VARCHAR(32)
        )
    '''))
    conn.execute(text(f'''
        ALTER TABLE "{name}".users
            ADD COLUMN IF NOT EXISTS first_name VARCHAR(100),
            ADD COLUMN IF NOT EXISTS last_name VARCHAR(100),
            ADD COLUMN IF NOT EXISTS driver_code VARCHAR(32)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".location_history (
            driver_id UUID NOT NULL REFERENCES "{name}".users(id),
            recorded_at TIMESTAMPTZ NOT NULL,
            latitude DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
            longitude DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
            PRIMARY KEY (driver_id, recorded_at)
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".generation_runs (
            id UUID PRIMARY KEY,
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 1),
            mode VARCHAR(16) NOT NULL CHECK (mode IN ('REPLACE','APPEND')),
            seed BIGINT NOT NULL,
            generator_version VARCHAR(64) NOT NULL,
            configuration_version VARCHAR(64) NOT NULL,
            configuration JSONB NOT NULL,
            route_snapshot_ids UUID[] NOT NULL,
            status VARCHAR(32) NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_generation_runs_revision
        ON "{name}".generation_runs(dataset_revision)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".ground_truth_events (
            id UUID PRIMARY KEY,
            generation_run_id UUID NOT NULL REFERENCES "{name}".generation_runs(id),
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 1),
            driver_id UUID NOT NULL REFERENCES "{name}".users(id),
            event_type VARCHAR(32) NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ,
            attributes JSONB NOT NULL
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_ground_truth_scope
        ON "{name}".ground_truth_events(dataset_revision, driver_id, started_at)
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_ground_truth_event_type
        ON "{name}".ground_truth_events(event_type)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".route_snapshots (
            id UUID PRIMARY KEY,
            provider VARCHAR(64) NOT NULL,
            provider_request JSONB NOT NULL,
            provider_response_hash CHAR(64) NOT NULL,
            geometry_geojson JSONB NOT NULL,
            road_attributes JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".driver_identity_code_sequence (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            next_value BIGINT NOT NULL CHECK (next_value >= 1)
        )
    '''))
    conn.execute(text(f'''
        INSERT INTO "{name}".driver_identity_code_sequence(singleton, next_value)
        SELECT TRUE, COALESCE(MAX(SUBSTRING(driver_code FROM '^DR-([0-9]+)$')::BIGINT), 0) + 1
        FROM "{name}".users
        WHERE driver_code ~ '^DR-[0-9]+$'
        ON CONFLICT (singleton) DO NOTHING
    '''))
    backfill_driver_identities(conn, test_id)
    conn.execute(text(f'''
        CREATE UNIQUE INDEX IF NOT EXISTS ux_users_driver_code
        ON "{name}".users(driver_code)
    '''))
    conn.execute(text(
        f'REVOKE ALL ON TABLE "{name}".driver_identity_code_sequence '
        'FROM PUBLIC, generator, analyzer, rag, evaluation'
    ))
    conn.execute(text(
        f'GRANT USAGE ON SCHEMA "{name}" TO generator, analyzer, rag, evaluation'
    ))
    conn.execute(text(f'REVOKE ALL ON SCHEMA "{name}" FROM generator_runtime'))
    conn.execute(text(f'GRANT USAGE ON SCHEMA "{name}" TO generator_runtime'))
    conn.execute(text(f'REVOKE ALL ON ALL TABLES IN SCHEMA "{name}" FROM generator_runtime'))
    conn.execute(text(f'GRANT SELECT ON TABLE "{name}".location_history TO generator_runtime'))
    conn.execute(text(f'REVOKE ALL ON ALL TABLES IN SCHEMA "{name}" FROM analyzer, rag'))
    conn.execute(text(f'''
        REVOKE ALL (id,first_name,last_name,display_name,driver_code)
        ON TABLE "{name}".users FROM analyzer, rag
    '''))
    conn.execute(text(f'''
        GRANT SELECT (id,first_name,last_name,display_name,driver_code)
        ON TABLE "{name}".users TO analyzer, rag
    '''))
    conn.execute(text(
        f'GRANT SELECT ON TABLE "{name}".location_history TO analyzer, rag'
    ))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".analysis_runs (
            analysis_run_id UUID PRIMARY KEY,
            test_environment_id UUID NOT NULL,
            job_id UUID NOT NULL UNIQUE,
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 0),
            input_observation_checksum CHAR(64),
            driver_identity_snapshot_checksum CHAR(64),
            analyzer_version VARCHAR(64) NOT NULL,
            effective_analysis_configuration JSONB NOT NULL,
            analysis_configuration_hash CHAR(64) NOT NULL,
            detector_versions JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            geographic_provider_version VARCHAR(64),
            geographic_dataset_checksum CHAR(64),
            enrichment_configuration JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            enrichment_configuration_hash CHAR(64),
            execution_started_at TIMESTAMPTZ,
            execution_finished_at TIMESTAMPTZ,
            execution_duration_seconds DOUBLE PRECISION,
            result_checksum CHAR(64),
            result_statistics JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            provider_warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
            status VARCHAR(16) NOT NULL CHECK (
                status IN ('PENDING','RUNNING','COMPLETED','FAILED','CANCELLED')
            ),
            publication_status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (
                publication_status IN ('PENDING','PUBLISHED','REJECTED')
            ),
            error_details JSONB,
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (input_observation_checksum IS NULL OR input_observation_checksum ~ '^[0-9a-f]{{64}}$'),
            CHECK (driver_identity_snapshot_checksum IS NULL OR driver_identity_snapshot_checksum ~ '^[0-9a-f]{{64}}$'),
            CHECK (result_checksum IS NULL OR result_checksum ~ '^[0-9a-f]{{64}}$')
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_analysis_runs_revision_created
        ON "{name}".analysis_runs(dataset_revision, created_at DESC)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".analyzed_events (
            analysis_run_id UUID NOT NULL REFERENCES "{name}".analysis_runs(analysis_run_id),
            event_id UUID NOT NULL,
            driver_id UUID NOT NULL,
            event_type VARCHAR(32) NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NOT NULL,
            duration_seconds DOUBLE PRECISION NOT NULL CHECK (duration_seconds >= 0),
            distance_meters DOUBLE PRECISION,
            evidence_quality VARCHAR(16) NOT NULL,
            payload JSONB NOT NULL,
            PRIMARY KEY (analysis_run_id, event_id)
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_analyzed_events_filter
        ON "{name}".analyzed_events(analysis_run_id, driver_id, event_type, started_at, event_id)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".analyzed_trips (
            analysis_run_id UUID NOT NULL REFERENCES "{name}".analysis_runs(analysis_run_id),
            trip_id UUID NOT NULL,
            driver_id UUID NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL,
            PRIMARY KEY (analysis_run_id, trip_id)
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_analyzed_trips_filter
        ON "{name}".analyzed_trips(analysis_run_id, driver_id, started_at, trip_id)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".analysis_summaries (
            analysis_run_id UUID NOT NULL REFERENCES "{name}".analysis_runs(analysis_run_id),
            summary_id UUID NOT NULL,
            driver_id UUID NOT NULL,
            summary_type VARCHAR(24) NOT NULL CHECK (
                summary_type IN ('DAILY','DRIVER_PERIOD')
            ),
            local_date DATE,
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL,
            PRIMARY KEY (analysis_run_id, summary_id)
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_analysis_summaries_filter
        ON "{name}".analysis_summaries(analysis_run_id, summary_type, driver_id, local_date, summary_id)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".document_corpora (
            corpus_id UUID PRIMARY KEY,
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 0),
            driver_identity_snapshot_checksum CHAR(64) NOT NULL,
            chunking_strategy_id VARCHAR(128) NOT NULL,
            chunking_strategy_version VARCHAR(64) NOT NULL,
            effective_chunking_configuration JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            chunking_configuration_hash CHAR(64) NOT NULL,
            corpus_checksum CHAR(64) NOT NULL,
            document_count INTEGER NOT NULL CHECK (document_count >= 0),
            document_statistics JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            estimated_token_count INTEGER NOT NULL CHECK (estimated_token_count >= 0),
            geographic_provenance JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            status VARCHAR(16) NOT NULL CHECK (status IN ('PUBLISHED','RETIRED')),
            created_at TIMESTAMPTZ NOT NULL,
            published_at TIMESTAMPTZ NOT NULL,
            CHECK (driver_identity_snapshot_checksum ~ '^[0-9a-f]{{64}}$'),
            CHECK (chunking_configuration_hash ~ '^[0-9a-f]{{64}}$'),
            CHECK (corpus_checksum ~ '^[0-9a-f]{{64}}$')
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".analysis_run_corpora (
            analysis_run_id UUID NOT NULL REFERENCES "{name}".analysis_runs(analysis_run_id),
            corpus_id UUID NOT NULL REFERENCES "{name}".document_corpora(corpus_id),
            PRIMARY KEY (analysis_run_id, corpus_id)
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".semantic_documents (
            corpus_id UUID NOT NULL REFERENCES "{name}".document_corpora(corpus_id),
            document_id UUID NOT NULL,
            driver_id UUID NOT NULL,
            driver_display_name VARCHAR(100),
            driver_code VARCHAR(32),
            document_type VARCHAR(64) NOT NULL,
            event_type VARCHAR(32),
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            language VARCHAR(16) NOT NULL,
            started_at TIMESTAMPTZ,
            ended_at TIMESTAMPTZ,
            local_date DATE,
            geographic_names JSONB NOT NULL DEFAULT '[]'::jsonb,
            road_references JSONB NOT NULL DEFAULT '[]'::jsonb,
            evidence_quality VARCHAR(16),
            content_checksum CHAR(64) NOT NULL,
            source_event_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            source_trip_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            source_summary_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            source_interval_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            parent_document_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            metadata JSONB NOT NULL,
            content_tokens INTEGER NOT NULL DEFAULT 0 CHECK (content_tokens >= 0),
            PRIMARY KEY (corpus_id, document_id),
            CHECK (content_checksum ~ '^[0-9a-f]{{64}}$')
        )
    '''))
    conn.execute(text(f'''
        ALTER TABLE "{name}".semantic_documents
        ADD COLUMN IF NOT EXISTS source_interval_ids JSONB
        NOT NULL DEFAULT '[]'::jsonb
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_semantic_documents_filter
        ON "{name}".semantic_documents(
            corpus_id, driver_id, document_type, event_type, local_date, started_at, document_id
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_semantic_documents_geography
        ON "{name}".semantic_documents USING GIN (geographic_names)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".active_analysis_selection (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            analysis_run_id UUID NOT NULL REFERENCES "{name}".analysis_runs(analysis_run_id),
            corpus_id UUID NOT NULL REFERENCES "{name}".document_corpora(corpus_id),
            selected_at TIMESTAMPTZ NOT NULL,
            selected_by VARCHAR(64) NOT NULL
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".embedding_indexes (
            embedding_index_id UUID PRIMARY KEY,
            identity_checksum CHAR(64) NOT NULL UNIQUE
                CHECK (identity_checksum ~ '^[0-9a-f]{{64}}$'),
            corpus_id UUID NOT NULL REFERENCES "{name}".document_corpora(corpus_id),
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 0),
            corpus_checksum CHAR(64) NOT NULL CHECK (corpus_checksum ~ '^[0-9a-f]{{64}}$'),
            driver_identity_snapshot_checksum CHAR(64) NOT NULL
                CHECK (driver_identity_snapshot_checksum ~ '^[0-9a-f]{{64}}$'),
            provider_id VARCHAR(64) NOT NULL,
            model_id VARCHAR(128) NOT NULL,
            model_version VARCHAR(128),
            requested_dimensions INTEGER NOT NULL CHECK (requested_dimensions > 0),
            actual_dimensions INTEGER CHECK (actual_dimensions > 0),
            effective_configuration JSONB NOT NULL,
            configuration_checksum CHAR(64) NOT NULL
                CHECK (configuration_checksum ~ '^[0-9a-f]{{64}}$'),
            input_construction_policy VARCHAR(64) NOT NULL,
            input_construction_version VARCHAR(32) NOT NULL,
            distance_metric VARCHAR(16) NOT NULL CHECK (distance_metric = 'cosine'),
            expected_document_count INTEGER NOT NULL CHECK (expected_document_count >= 0),
            vector_count INTEGER NOT NULL DEFAULT 0 CHECK (vector_count >= 0),
            status VARCHAR(16) NOT NULL CHECK (
                status IN ('BUILDING','READY','FAILED','STALE')
            ),
            created_at TIMESTAMPTZ NOT NULL,
            ready_at TIMESTAMPTZ
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_embedding_indexes_corpus
        ON "{name}".embedding_indexes(corpus_id, created_at DESC)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".embedding_runs (
            embedding_run_id UUID PRIMARY KEY,
            core_job_id UUID NOT NULL UNIQUE,
            embedding_index_id UUID NOT NULL
                REFERENCES "{name}".embedding_indexes(embedding_index_id),
            corpus_id UUID NOT NULL REFERENCES "{name}".document_corpora(corpus_id),
            dataset_revision INTEGER NOT NULL CHECK (dataset_revision >= 0),
            corpus_checksum CHAR(64) NOT NULL CHECK (corpus_checksum ~ '^[0-9a-f]{{64}}$'),
            driver_identity_snapshot_checksum CHAR(64) NOT NULL
                CHECK (driver_identity_snapshot_checksum ~ '^[0-9a-f]{{64}}$'),
            provider_id VARCHAR(64) NOT NULL,
            model_id VARCHAR(128) NOT NULL,
            requested_dimensions INTEGER NOT NULL CHECK (requested_dimensions > 0),
            actual_dimensions INTEGER CHECK (actual_dimensions > 0),
            effective_configuration JSONB NOT NULL,
            configuration_checksum CHAR(64) NOT NULL
                CHECK (configuration_checksum ~ '^[0-9a-f]{{64}}$'),
            input_construction_policy VARCHAR(64) NOT NULL,
            input_construction_version VARCHAR(32) NOT NULL,
            expected_document_count INTEGER NOT NULL CHECK (expected_document_count >= 0),
            processed_document_count INTEGER NOT NULL DEFAULT 0
                CHECK (processed_document_count >= 0),
            api_request_count INTEGER NOT NULL DEFAULT 0 CHECK (api_request_count >= 0),
            retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
            token_usage JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            cache_reuse_count INTEGER NOT NULL DEFAULT 0 CHECK (cache_reuse_count >= 0),
            provider_duration_seconds DOUBLE PRECISION
                CHECK (provider_duration_seconds >= 0),
            status VARCHAR(16) NOT NULL CHECK (
                status IN ('PENDING','RUNNING','COMPLETED','FAILED','CANCELLED')
            ),
            publication_status VARCHAR(16) NOT NULL CHECK (
                publication_status IN ('PENDING','PUBLISHED','REJECTED')
            ),
            failure_details JSONB,
            created_at TIMESTAMPTZ NOT NULL,
            started_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            duration_seconds DOUBLE PRECISION CHECK (duration_seconds >= 0)
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_embedding_runs_corpus_created
        ON "{name}".embedding_runs(corpus_id, created_at DESC)
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".document_embeddings (
            embedding_index_id UUID NOT NULL
                REFERENCES "{name}".embedding_indexes(embedding_index_id),
            corpus_id UUID NOT NULL,
            document_id UUID NOT NULL,
            document_content_checksum CHAR(64) NOT NULL
                CHECK (document_content_checksum ~ '^[0-9a-f]{{64}}$'),
            embedded_text_checksum CHAR(64) NOT NULL
                CHECK (embedded_text_checksum ~ '^[0-9a-f]{{64}}$'),
            embedding vector NOT NULL,
            vector_dimensions INTEGER NOT NULL CHECK (vector_dimensions > 0),
            vector_checksum CHAR(64) NOT NULL
                CHECK (vector_checksum ~ '^[0-9a-f]{{64}}$'),
            created_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (embedding_index_id, document_id),
            FOREIGN KEY (corpus_id, document_id)
                REFERENCES "{name}".semantic_documents(corpus_id, document_id),
            CHECK (vector_dims(embedding) = vector_dimensions)
        )
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".embedding_vector_cache (
            cache_key CHAR(64) PRIMARY KEY CHECK (cache_key ~ '^[0-9a-f]{{64}}$'),
            provider_id VARCHAR(64) NOT NULL,
            model_id VARCHAR(128) NOT NULL,
            model_version VARCHAR(128),
            vector_dimensions INTEGER NOT NULL CHECK (vector_dimensions > 0),
            input_checksum CHAR(64) NOT NULL
                CHECK (input_checksum ~ '^[0-9a-f]{{64}}$'),
            configuration_checksum CHAR(64) NOT NULL
                CHECK (configuration_checksum ~ '^[0-9a-f]{{64}}$'),
            input_construction_policy VARCHAR(64) NOT NULL,
            input_construction_version VARCHAR(32) NOT NULL,
            embedding vector NOT NULL,
            vector_checksum CHAR(64) NOT NULL
                CHECK (vector_checksum ~ '^[0-9a-f]{{64}}$'),
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (vector_dims(embedding) = vector_dimensions)
        )
    '''))
    conn.execute(text(f'''
        GRANT SELECT ON TABLE "{name}".analysis_runs,
            "{name}".analyzed_events, "{name}".analyzed_trips,
            "{name}".analysis_summaries, "{name}".document_corpora,
            "{name}".analysis_run_corpora, "{name}".semantic_documents,
            "{name}".active_analysis_selection TO analyzer
    '''))
    conn.execute(text(f'''
        GRANT SELECT ON TABLE "{name}".document_corpora,
            "{name}".semantic_documents, "{name}".active_analysis_selection
        TO rag
    '''))
    conn.execute(text(f'''
        GRANT SELECT ON TABLE "{name}".embedding_runs,
            "{name}".embedding_indexes TO rag
    '''))
    conn.execute(text(f'''
        GRANT SELECT, INSERT, UPDATE ON TABLE "{name}".document_embeddings,
            "{name}".embedding_vector_cache TO rag
    '''))
    conn.execute(text(f'''
        CREATE TABLE IF NOT EXISTS "{name}".rag_answer_history (
            answer_id UUID PRIMARY KEY,
            query TEXT NOT NULL CHECK (length(query) BETWEEN 1 AND 4000),
            outcome VARCHAR(32) NOT NULL,
            answer_payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        )
    '''))
    conn.execute(text(f'''
        CREATE INDEX IF NOT EXISTS ix_rag_answer_history_created
        ON "{name}".rag_answer_history(created_at DESC, answer_id)
    '''))
    conn.execute(text(f'''
        GRANT SELECT, INSERT, DELETE ON TABLE "{name}".rag_answer_history TO rag
    '''))
    conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE "{name}".users TO generator'))
    conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE "{name}".location_history TO generator'))
    conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE "{name}".generation_runs TO generator'))
    conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE "{name}".ground_truth_events TO generator'))
    conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE "{name}".route_snapshots TO generator'))
    conn.execute(text(
        f'GRANT SELECT ON TABLE "{name}".users, "{name}".generation_runs, '
        f'"{name}".ground_truth_events TO evaluation'
    ))
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "001"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "002"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "003"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "004"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "005"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "006"})
    conn.execute(text(
        f'INSERT INTO "{name}".schema_migrations(version) VALUES (:version) ON CONFLICT (version) DO NOTHING'
    ), {"version": "005"})


def allocate_driver_codes(conn, test_schema: str, driver_ids: list[str]) -> dict[str, str]:
    """Reserve non-reusable per-environment codes in the caller's transaction."""
    if not SCHEMA_RE.fullmatch(test_schema):
        raise ValueError("invalid test schema name")
    identifiers = sorted({str(UUID(value)) for value in driver_ids})
    if not identifiers:
        return {}
    first_number = conn.execute(text(f'''
        UPDATE "{test_schema}".driver_identity_code_sequence
        SET next_value = next_value + :count
        WHERE singleton = TRUE
        RETURNING next_value - :count
    '''), {"count": len(identifiers)}).scalar_one()
    return {
        driver_id: format_driver_code(first_number + index)
        for index, driver_id in enumerate(identifiers)
    }


def backfill_driver_identities(conn, test_id) -> None:
    """Backfill recognized synthetic placeholders without altering other users."""
    name = schema_name(test_id)
    rows = conn.execute(text(f'''
        SELECT id, first_name, last_name, display_name, driver_code
        FROM "{name}".users
        WHERE display_name ~ '^Synthetic Driver [1-9][0-9]*$'
          AND (first_name IS NULL OR last_name IS NULL OR driver_code IS NULL)
        ORDER BY id
        FOR UPDATE
    ''')).mappings().all()
    legacy_synthetic_ids = [row["id"] for row in rows]
    synthetic_names = assign_synthetic_names(legacy_synthetic_ids)
    codes = allocate_driver_codes(
        conn,
        name,
        [str(row["id"]) for row in rows if row["driver_code"] is None],
    )
    for row in rows:
        driver_id = str(row["id"])
        generated_first, generated_last = synthetic_names[row["id"]]
        first_name = row["first_name"] or generated_first
        last_name = row["last_name"] or generated_last
        driver_code = row["driver_code"] or codes[driver_id]
        conn.execute(text(f'''
            UPDATE "{name}".users
            SET first_name = :first_name, last_name = :last_name,
                display_name = :display_name, driver_code = :driver_code
            WHERE id = :id
        '''), {
            "first_name": first_name,
            "last_name": last_name,
            "display_name": f"{first_name} {last_name}",
            "driver_code": driver_code,
            "id": row["id"],
        })


def revoke_component_ground_truth(conn, test_id):
    name = schema_name(test_id)
    conn.execute(text(f'REVOKE ALL ON TABLE "{name}".ground_truth_events FROM analyzer, rag'))


def initialize():
    with engine.begin() as conn:
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS core"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS core.infrastructure_status "
            "(id INTEGER PRIMARY KEY, state VARCHAR(32) NOT NULL, updated_at TIMESTAMPTZ NOT NULL)"
        ))
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('rag_driver_work.core.initialization'))"))
    try:
        run_core_migrations()
        with engine.begin() as conn:
            install_roles(conn)
            conn.execute(text(
                "CREATE TABLE IF NOT EXISTS core.infrastructure_status "
                "(id INTEGER PRIMARY KEY, state VARCHAR(32) NOT NULL, updated_at TIMESTAMPTZ NOT NULL)"
            ))
            conn.execute(text(
                "INSERT INTO core.infrastructure_status(id,state,updated_at) "
                "VALUES (1,'MIGRATING',NOW()) "
                "ON CONFLICT(id) DO UPDATE SET state='MIGRATING',updated_at=NOW()"
            ))
        db = SessionLocal()
        try:
            tests = db.execute(text("SELECT id FROM core.test_environments")).all()
            for row in tests:
                with engine.begin() as conn:
                    migrate_test_schema(conn, row.id)
                    revoke_component_ground_truth(conn, row.id)
            recover_stale_jobs()
        finally:
            db.close()
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO core.infrastructure_status(id,state,updated_at) "
                "VALUES (1,'READY',NOW()) "
                "ON CONFLICT(id) DO UPDATE SET state='READY',updated_at=NOW()"
            ))
        return {"ready": True, "state": "READY", "postgres_ready": True, "migrations": True}
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO core.infrastructure_status(id,state,updated_at) "
                "VALUES (1,'FAILED',NOW()) "
                "ON CONFLICT(id) DO UPDATE SET state='FAILED',updated_at=NOW()"
            ))
        return {"ready": False, "state": "FAILED", "postgres_ready": True, "migrations": False, "error": str(exc)}


def recover_stale_jobs():
    now = utcnow()
    with engine.begin() as conn:
        stale = conn.execute(text("""
            SELECT j.id, j.status, j.component, j.test_id
            FROM core.jobs j
            JOIN core.test_locks l ON l.job_id = j.id
            WHERE l.expires_at < :now
              AND j.status IN ('PENDING','RUNNING','CANCELLING')
        """), {"now": now}).mappings().all()
        for row in stale:
            status = "CANCELLED" if row["status"] == "CANCELLING" else "FAILED"
            stale_error = {
                "code": "STALE_LOCK",
                "message": "Lock lease expired before job completion.",
            }
            conn.execute(text("""
                UPDATE core.jobs
                SET status=CAST(:status AS VARCHAR), finished_at=COALESCE(finished_at,:now),
                    error_details=CASE WHEN CAST(:status AS VARCHAR)='FAILED'
                        THEN CAST(:stale_error AS json)
                        ELSE error_details END
                WHERE id=:id
            """), {
                "status": status,
                "now": now,
                "id": row["id"],
                "stale_error": json.dumps(stale_error),
            })
            if row["component"] == "analyzer" and row["test_id"] is not None:
                test_schema = schema_name(row["test_id"])
                conn.execute(text(f'''
                    UPDATE "{test_schema}".analysis_runs
                    SET status=:status,publication_status='REJECTED',
                        execution_finished_at=COALESCE(execution_finished_at,:now),
                        error_details=CAST(:error AS jsonb)
                    WHERE job_id=:id AND status IN ('PENDING','RUNNING')
                '''), {
                    "status": status,
                    "now": now,
                    "error": json.dumps(stale_error),
                    "id": row["id"],
                })
            if row["component"] == "rag" and row["test_id"] is not None:
                test_schema = schema_name(row["test_id"])
                conn.execute(text(f'''
                    UPDATE "{test_schema}".embedding_runs
                    SET status=:status,publication_status='REJECTED',
                        failure_details=CAST(:error AS jsonb),
                        completed_at=COALESCE(completed_at,:now)
                    WHERE core_job_id=:id AND status IN ('PENDING','RUNNING')
                '''), {
                    "status": status,
                    "error": json.dumps(stale_error),
                    "now": now,
                    "id": row["id"],
                })
                conn.execute(text(f'''
                    UPDATE "{test_schema}".embedding_indexes i
                    SET status='FAILED'
                    WHERE i.status='BUILDING'
                      AND EXISTS (
                          SELECT 1 FROM "{test_schema}".embedding_runs r
                          WHERE r.embedding_index_id=i.embedding_index_id
                            AND r.core_job_id=:id
                      )
                '''), {"id": row["id"]})
            conn.execute(text("DELETE FROM core.test_locks WHERE job_id=:id"), {"id": row["id"]})
