from datetime import date, datetime, timezone
from unittest.mock import Mock, patch
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.main import RetrievalSearchRequest, app
from embeddings.models import EmbeddingBatchResult, EmbeddingResult
from embeddings.models import EmbeddingProviderError
from retrieval.query_understanding import (
    QueryUnderstandingError,
    classify_query_intent,
    resolve_document_types,
    resolve_drivers,
    resolve_temporal_filter,
)
from retrieval.service import (
    RetrievalError,
    _serialize_document,
    _validate_index,
    search_retrieval,
)
from vector_store.repository import _retrieval_filter_clause, authorized_test_schema


DRIVER_A = "55a868d5-35fd-5d36-ae45-bf7621cfb72b"
DRIVER_B = "61b8e3f2-44b3-4f82-82ac-6c8c064a02e9"
DRIVER_C = "c50ac127-9d2b-44c8-ae13-3b548d230e65"
TEST_ID = "3844e05d-79bd-4a8e-bacc-797fbf48af15"
CORPUS_ID = "dd997187-6f76-58dc-ab46-d361b2570da1"
INDEX_ID = "9c334820-4953-5bbb-86c1-db729d7b6ad2"
DRIVERS = [
    {
        "driver_id": DRIVER_A,
        "first_name": "Руслан",
        "last_name": "Макаров",
        "display_name": "Руслан Макаров",
        "driver_code": "DR-001",
    },
    {
        "driver_id": DRIVER_B,
        "first_name": "Руслан",
        "last_name": "Иванов",
        "display_name": "Руслан Иванов",
        "driver_code": "DR-002",
    },
    {
        "driver_id": DRIVER_C,
        "first_name": "Елена",
        "last_name": "Ёлёнова",
        "display_name": "Елена Ёлёнова",
        "driver_code": "DR-003",
    },
]


def test_driver_resolver_supports_code_names_and_unicode_normalization():
    cases = (
        ("Расскажи о DR-001", DRIVER_A),
        ("Расскажи о водителе DR-001", DRIVER_A),
        ("Расскажи о DR-001 водителе", DRIVER_A),
        (f"Расскажи о водителе {DRIVER_A.upper()}", DRIVER_A),
        ("Руслан Макаров", DRIVER_A),
        ("о Руслане", None),
        ("для Макарову", DRIVER_A),
        ("ЕЛЕНА ЕЛЁНОВОЙ", DRIVER_C),
    )
    for query, expected in cases:
        ids, result = resolve_drivers(query, DRIVERS, None)
        if expected is None:
            assert result["status"] == "AMBIGUOUS"
        else:
            assert ids == [expected]
            assert result["status"] == "RESOLVED"


def test_driver_resolver_marks_duplicate_names_and_unknown_mentions():
    ids, result = resolve_drivers("Руслан", DRIVERS, None)
    assert ids is None
    assert result["status"] == "AMBIGUOUS"
    assert {item["driver_id"] for item in result["candidate_drivers"]} == {DRIVER_A, DRIVER_B}

    ids, result = resolve_drivers("водителя DR-999", DRIVERS, None)
    assert ids is None
    assert result["status"] == "NOT_FOUND"
    ids, result = resolve_drivers("водитель aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", DRIVERS, None)
    assert ids is None
    assert result["status"] == "NOT_FOUND"


@pytest.mark.parametrize("query", [
    "Кто из водителей чаще превышал скорость?",
    "Где водители чаще всего останавливались?",
    "Кто из водителей проехал больше всего?",
    "Опиши случаи возможного превышения скорости.",
    "Which driver exceeded the speed limit most often?",
    "водитель Несуществующий",
    "у неизвестного водителя",
])
def test_unrecognized_words_do_not_imply_driver_reference(query):
    ids, result = resolve_drivers(query, DRIVERS, None)
    assert ids is None
    assert result["status"] == "NOT_SPECIFIED"


def test_known_name_and_explicit_code_resolve_in_requested_questions():
    drivers = DRIVERS + [{
        "driver_id": "c0f726f2-e1e2-490f-9cad-34c0975b4991",
        "first_name": "Максим", "last_name": "Попов",
        "display_name": "Максим Попов", "driver_code": "DR-004",
    }]
    assert resolve_drivers("С какой скоростью двигался Максим Попов?", drivers, None)[0] == [
        "c0f726f2-e1e2-490f-9cad-34c0975b4991"
    ]
    assert resolve_drivers("Где останавливался водитель DR-003?", drivers, None)[0] == [DRIVER_C]
    assert resolve_drivers("Где останавливался водитель DR-999?", drivers, None)[1]["status"] == "NOT_FOUND"
    assert resolve_drivers("Где останавливался водитель Руслан?", drivers, None)[1]["status"] == "AMBIGUOUS"
    assert classify_query_intent("Кто из водителей чаще превышал скорость?")["mode"] == "STRUCTURED_AGGREGATION"


def test_driver_resolver_allows_explicit_multi_driver_and_detects_conflict():
    ids, result = resolve_drivers("Сравни водителей", DRIVERS, [UUID(DRIVER_A), UUID(DRIVER_B)])
    assert ids == [DRIVER_A, DRIVER_B]
    assert result["status"] == "RESOLVED"


def test_driver_resolver_rejects_structured_natural_language_conflict():
    with pytest.raises(QueryUnderstandingError) as error:
        resolve_drivers("Руслан Макаров", DRIVERS, [UUID(DRIVER_B)])
    assert error.value.code == "DRIVER_FILTER_CONFLICT"


def test_temporal_parser_handles_dates_ranges_relative_dates_and_timezone():
    reference = datetime(2026, 1, 7, 12, 0, tzinfo=timezone.utc)
    single = resolve_temporal_filter(
        "События 5 января 2026 года",
        structured_start=None,
        structured_end=None,
        reference_timestamp=reference,
    )
    assert single.start_at == datetime(2026, 1, 4, 19, tzinfo=timezone.utc)
    assert single.end_at == datetime(2026, 1, 5, 19, tzinfo=timezone.utc)

    date_range = resolve_temporal_filter(
        "с 5 по 7 января 2026 года",
        structured_start=None,
        structured_end=None,
        reference_timestamp=reference,
    )
    assert date_range.start_at == datetime(2026, 1, 4, 19, tzinfo=timezone.utc)
    assert date_range.end_at == datetime(2026, 1, 7, 19, tzinfo=timezone.utc)

    relative = resolve_temporal_filter(
        "за последние 7 дней",
        structured_start=None,
        structured_end=None,
        reference_timestamp=reference,
    )
    assert relative.start_at == datetime(2025, 12, 31, 12, tzinfo=timezone.utc)
    assert relative.end_at == reference
    assert relative.diagnostics["reference_timestamp"] == reference.isoformat()


def test_temporal_parser_uses_reference_year_and_rejects_unsupported_dates():
    reference = datetime(2026, 6, 15, 10, tzinfo=timezone.utc)
    result = resolve_temporal_filter(
        "5 января",
        structured_start=None,
        structured_end=None,
        reference_timestamp=reference,
    )
    assert result.start_at == datetime(2026, 1, 4, 19, tzinfo=timezone.utc)

    for query in (
        "позавчера",
        "в 2026 году",
        "в 2026",
        "за прошлый месяц",
        "на следующей неделе",
        "с 5 по 7",
        "события 05.01.2026",
        "31 февраля 2026 года",
        "за последние 400 дней",
        "5 января и позавчера",
    ):
        with pytest.raises(QueryUnderstandingError) as error:
            resolve_temporal_filter(
                query,
                structured_start=None,
                structured_end=None,
                reference_timestamp=reference,
            )
        assert error.value.code == "UNSUPPORTED_TEMPORAL_EXPRESSION"


def test_temporal_parser_intersects_structured_and_natural_ranges():
    reference = datetime(2026, 1, 7, 12, tzinfo=timezone.utc)
    result = resolve_temporal_filter(
        "5 января 2026 года",
        structured_start=datetime(2026, 1, 5, 0, tzinfo=timezone.utc),
        structured_end=datetime(2026, 1, 6, 0, tzinfo=timezone.utc),
        reference_timestamp=reference,
    )
    assert result.start_at == datetime(2026, 1, 5, 0, tzinfo=timezone.utc)
    assert result.end_at == datetime(2026, 1, 5, 19, tzinfo=timezone.utc)


def test_document_type_mapping_does_not_conflate_visits_and_proximity():
    proximity, _ = resolve_document_types("Где был рядом с городом?", None)
    assert proximity == ["CITY_PROXIMITY"]

    visits, _ = resolve_document_types("В каких городах был водитель?", None)
    assert visits == ["CITY_VISIT"]

    stops, _ = resolve_document_types("Где останавливался водитель?", None)
    assert stops == ["STOP_EVENT"]

    gaps, _ = resolve_document_types("Были ли пропуски GPS?", None)
    assert gaps == ["OBSERVATION_GAP"]


def test_document_type_conflict_and_aggregation_intent_are_explicit():
    with pytest.raises(QueryUnderstandingError) as error:
        resolve_document_types("Были ли пропуски GPS?", ["STOP_EVENT"])
    assert error.value.code == "DOCUMENT_TYPE_FILTER_CONFLICT"
    assert classify_query_intent("Сколько остановок было у водителя?")["mode"] == "STRUCTURED_AGGREGATION"
    assert classify_query_intent("Какое расстояние проехал водитель?")["mode"] == "STRUCTURED_AGGREGATION"
    assert resolve_document_types("Какое расстояние проехал водитель?", None)[0] == ["MOVEMENT_SEGMENT"]
    assert classify_query_intent("Покажи все события")["mode"] == "EXHAUSTIVE_EVIDENCE"


def test_sql_filters_are_parameterized_and_use_half_open_interval_overlap():
    conditions, params, expanding = _retrieval_filter_clause(
        driver_ids=[DRIVER_A],
        start_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        document_types=["STOP_EVENT'); SELECT * FROM core.jobs; --"],
        evidence_qualities=["HIGH"],
    )
    clause = " ".join(conditions)
    assert "sd.ended_at > :time_start" in clause
    assert "sd.started_at < :time_end" in clause
    assert "IN :driver_ids" in clause
    assert params["document_types"] == ["STOP_EVENT'); SELECT * FROM core.jobs; --"]
    assert "driver_ids" in expanding and "document_types" in expanding
    assert "core.jobs" not in clause
    with pytest.raises(ValueError):
        authorized_test_schema("test_123; DROP SCHEMA core CASCADE")


def _index():
    return {
        "embedding_index_id": INDEX_ID,
        "corpus_id": CORPUS_ID,
        "dataset_revision": 1,
        "corpus_checksum": "a" * 64,
        "driver_identity_snapshot_checksum": "b" * 64,
        "provider_id": "openai",
        "model_id": "text-embedding-3-small",
        "requested_dimensions": 2,
        "actual_dimensions": 2,
        "effective_configuration": {
            "provider_id": "openai",
            "model_id": "text-embedding-3-small",
            "requested_dimensions": 2,
            "input_construction_policy": "content-only",
            "input_construction_version": "1.0.0",
            "api_base_url": "https://api.openai.com/v1",
        },
        "configuration_checksum": "c" * 64,
        "distance_metric": "cosine",
        "expected_document_count": 2,
        "vector_count": 2,
        "status": "READY",
    }


def _corpus():
    return {
        "corpus_id": CORPUS_ID,
        "status": "PUBLISHED",
        "corpus_valid": True,
        "dataset_revision": 1,
        "corpus_checksum": "a" * 64,
        "driver_identity_snapshot_checksum": "b" * 64,
        "document_count": 2,
    }


class _Core:
    def __init__(self):
        self.test_reads = 0

    def get_test(self, _test_id):
        self.test_reads += 1
        return {"id": TEST_ID, "status": "READY", "dataset_revision": 1}

    def get_drivers(self, _test_id):
        return {"test_id": TEST_ID, "dataset_revision": 1, "drivers": DRIVERS}


class _Analyzer:
    def find_corpus(self, _test_id, _corpus_id):
        return _corpus()


def test_ambiguous_driver_requires_clarification_before_database_or_provider_search(monkeypatch):
    class AmbiguousCore(_Core):
        def get_drivers(self, _test_id):
            return {"test_id": TEST_ID, "dataset_revision": 1, "drivers": DRIVERS}

    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    eligible_count = Mock()
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", eligible_count)
    provider_factory = Mock()
    with pytest.raises(RetrievalError) as error:
        search_retrieval(
            TEST_ID,
            {
                "query": "Водитель Руслан",
                "corpus_id": CORPUS_ID,
                "embedding_index_id": INDEX_ID,
            },
            core=AmbiguousCore(),
            analyzer=_Analyzer(),
            provider_factory=provider_factory,
            credential_available=True,
        )

    assert error.value.code == "CLARIFICATION_REQUIRED"
    assert error.value.details["driver_resolution"]["status"] == "AMBIGUOUS"
    eligible_count.assert_not_called()
    provider_factory.assert_not_called()


def _ranked_row():
    return {
        "document_id": "ad8cf23e-017a-5426-b0f7-26c2785a989e",
        "document_type": "STOP_EVENT",
        "event_type": "STOP",
        "driver_id": DRIVER_A,
        "driver_code": "DR-001",
        "driver_display_name": "Руслан Макаров",
        "title": "Observed stop",
        "content": "The driver remained at the same location.",
        "language": "en",
        "started_at": datetime(2026, 1, 5, 1, tzinfo=timezone.utc),
        "ended_at": datetime(2026, 1, 5, 2, tzinfo=timezone.utc),
        "local_date": date(2026, 1, 5),
        "geographic_names": ["Astana"],
        "road_references": [],
        "evidence_quality": "MEDIUM",
        "content_checksum": "d" * 64,
        "metadata": {"evidence_limitations": ["A stop is not proof of rest."]},
        "source_references": {
            "source_event_ids": ["b07fa7d7-46c3-4bb5-b93c-b2f6ee860fe9"],
            "source_trip_ids": [],
            "source_summary_ids": [],
            "source_interval_ids": [],
        },
        "parent_document_ids": [],
        "cosine_distance": 0.1,
    }


def _batch():
    vector = (1.0, 0.0)
    result = EmbeddingResult(vector, "openai", "text-embedding-3-small", 2, 4, {})
    return EmbeddingBatchResult(
        (result,),
        "openai",
        "text-embedding-3-small",
        2,
        4,
        1,
        2,
        {},
    )


def test_search_retrieval_applies_filters_before_top_k_and_returns_provenance(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        "retrieval.service.repository.get_embedding_index",
        lambda *_args: _index(),
    )
    monkeypatch.setattr(
        "retrieval.service.repository.count_eligible_documents",
        lambda *args, **kwargs: seen.update({"count": (args, kwargs)}) or 1,
    )
    monkeypatch.setattr(
        "retrieval.service.repository.search_exact_cosine",
        lambda *args, **kwargs: seen.update({"search": (args, kwargs)}) or [_ranked_row()],
    )
    provider = Mock()
    provider.embed_documents.return_value = _batch()
    core = _Core()
    result = search_retrieval(
        TEST_ID,
        {
            "query": "Где останавливался Руслана Макарову 5 января 2026 года?",
            "corpus_id": CORPUS_ID,
            "embedding_index_id": INDEX_ID,
            "query_mode": "advanced",
            "top_k": 5,
        },
        core=core,
        analyzer=_Analyzer(),
        provider_factory=lambda _configuration: provider,
        credential_available=True,
    )

    assert seen["count"][1]["driver_ids"] == [DRIVER_A]
    assert seen["count"][1]["document_types"] == ["STOP_EVENT"]
    assert seen["count"][1]["start_at"] == datetime(2026, 1, 4, 19, tzinfo=timezone.utc)
    assert seen["search"][1]["top_k"] == 5
    assert seen["search"][1]["driver_ids"] == [DRIVER_A]
    assert result["documents"][0]["cosine_distance"] == 0.1
    assert result["documents"][0]["cosine_similarity"] == pytest.approx(0.9)
    assert result["documents"][0]["driver_display_name"] == "Руслан Макаров"
    assert result["documents"][0]["source_references"]["source_event_ids"]
    assert "vector" not in result["documents"][0]
    assert result["diagnostics"]["provider_usage"]["request_count_including_retries"] == 3
    assert result["diagnostics"]["query_intent"]["complete_answer_guaranteed"] is False


@pytest.mark.parametrize("query", [
    "Where do drivers usually exceed speed limits?",
    "Describe vehicle movements and stops.",
    "Were there any GPS signal interruptions?",
    "Where did the drivers stop?",
    "Где водители чаще всего нарушают скоростной режим?",
    "Где водители останавливались?",
    "Где водители останавливались позавчера?",
])
def test_default_semantic_pipeline_embeds_searches_and_generates_without_inferred_filters(monkeypatch, query):
    from app.answer import answer_query
    from llm.models import LLMGenerationResult
    from retrieval.service import search_retrieval as real_search

    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    count = Mock(return_value=1)
    search = Mock(return_value=[_ranked_row()])
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", count)
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", search)
    embedding = Mock()
    embedding.embed_documents.return_value = _batch()
    monkeypatch.setattr(
        "app.answer.search_retrieval",
        lambda *args, **kwargs: real_search(
            *args, **kwargs, provider_factory=lambda _: embedding, credential_available=True
        ),
    )
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    generation = Mock()
    generation.generate.return_value = LLMGenerationResult(
        text='{"answer":"The retrieved document describes a stop.","citations":["D1"],"confidence":"LOW","limitations":[]}',
        provider_id="openai", requested_model_id="gpt-4o-mini", actual_model_id="gpt-4o-mini",
        request_count=1, retry_count=0, input_tokens=10, output_tokens=5, request_id="test",
    )
    result = answer_query(
        TEST_ID, {"query": query, "corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID},
        core=_Core(), analyzer=_Analyzer(), provider=generation,
    )
    embedding.embed_documents.assert_called_once_with([query])
    search.assert_called_once()
    generation.generate.assert_called_once()
    assert result["diagnostics"]["execution_path"] == "semantic_search_and_llm"
    assert result["diagnostics"]["effective_filters"] == {
        "driver_ids": [], "document_types": [], "evidence_qualities": [],
        "time_range": {"start_at": None, "end_at": None},
    }
    assert any("frequencies, totals, or rankings" in item for item in result["limitations"])
    assert "never claim dataset-wide frequencies" in generation.generate.call_args.args[0][0]["content"]


def test_semantic_mode_enforces_explicit_filters_and_driver_references(monkeypatch):
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    count = Mock(return_value=0)
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", count)
    common = {"corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID}
    payload = {
        **common, "query": "Where did DR-001 stop last year?",
        "driver_ids": [UUID(DRIVER_A)], "document_types": ["STOP_EVENT"],
        "evidence_qualities": ["HIGH"],
        "time_range": {"start_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
    }
    result = search_retrieval(TEST_ID, payload, core=_Core(), analyzer=_Analyzer())
    assert result["diagnostics"]["effective_filters"] == {
        "driver_ids": [DRIVER_A], "document_types": ["STOP_EVENT"], "evidence_qualities": ["HIGH"],
        "time_range": {"start_at": "2026-01-01T00:00:00+00:00", "end_at": None},
    }
    assert count.call_args.kwargs["driver_ids"] == [DRIVER_A]
    for query, ids in (
        ("Where did DR-999 stop?", None),
        ("Where did DR-99 stop?", None),
        ("Where did DR-ABC stop?", None),
        ("Where did DR-001 stop?", [UUID(DRIVER_B)]),
        ("What happened?", [UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")]),
        ("Водитель Руслан", None),
    ):
        with pytest.raises(RetrievalError):
            search_retrieval(TEST_ID, {**common, "query": query, "driver_ids": ids}, core=_Core(), analyzer=_Analyzer())


def test_advanced_speeding_comparison_executes_complete_empty_aggregation(monkeypatch):
    from app.answer import answer_query
    import json

    corpus = {**_corpus(), "analysis_run_id": "330b4427-238d-4c8f-a5ef-90aa8d8a4c10"}
    analyzer = Mock()
    analyzer.find_corpus.return_value = corpus
    analyzer.list_corpus_documents.return_value = []
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", Mock(return_value=_index()))
    count = Mock(return_value=0)
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", count)
    vector_search = Mock()
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", vector_search)
    grouped_search = Mock()
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine_by_group", grouped_search)
    embedding_provider = Mock()
    monkeypatch.setattr("retrieval.service.OpenAIEmbeddingProvider", embedding_provider)
    saved = []
    monkeypatch.setattr("app.answer.history.save_answer", lambda _id, result: saved.append(json.loads(json.dumps(result))))
    llm = Mock()

    result = answer_query(
        TEST_ID,
        {"query": "Кто из водителей чаще превышал скорость?", "query_mode": "advanced",
         "corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID},
        core=_Core(), analyzer=analyzer, provider=llm,
    )

    assert result["outcome"] == "NO_EVIDENCE"
    assert "не обнаружено событий возможного превышения" in result["answer"]
    assert "не доказывает соблюдение" in result["answer"]
    assert result["diagnostics"]["execution_path"] == "structured_analyzer_calculation"
    assert result["diagnostics"]["effective_filters"]["driver_ids"] == []
    assert result["diagnostics"]["effective_filters"]["document_types"] == ["POSSIBLE_SPEEDING"]
    assert result["diagnostics"]["provider_usage"]["request_count_including_retries"] == 0
    assert result["diagnostics"]["generation"]["request_count_including_retries"] == 0
    assert result["citations"][0]["complete_source_enumerated"] is True
    assert result["citations"][0]["event_count"] == 0
    assert len(result["citations"][0]["per_driver_event_counts"]) == len(DRIVERS)
    assert saved[0]["citations"] == result["citations"]
    assert saved[0]["diagnostics"]["execution_path"] == result["diagnostics"]["execution_path"]
    analyzer.list_corpus_documents.assert_called_once()
    vector_search.assert_not_called()
    grouped_search.assert_not_called()
    embedding_provider.assert_not_called()
    llm.generate.assert_not_called()


def test_answer_retrieval_balances_top_k_across_requested_drivers_and_document_types(monkeypatch):
    seen = {}
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    monkeypatch.setattr(
        "retrieval.service.repository.count_eligible_documents",
        lambda *_args, **_kwargs: 12,
    )
    monkeypatch.setattr(
        "retrieval.service.repository.search_exact_cosine_by_group",
        lambda *args, **kwargs: seen.update({"search": (args, kwargs)}) or [_ranked_row()],
    )
    ordinary_search = Mock()
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", ordinary_search)
    provider = Mock()
    provider.embed_documents.return_value = _batch()

    result = search_retrieval(
        TEST_ID,
        {
            "query": "Сравни движение и остановки",
            "corpus_id": CORPUS_ID,
            "embedding_index_id": INDEX_ID,
            "driver_ids": [DRIVER_A, DRIVER_B],
            "document_types": ["MOVEMENT_SEGMENT", "STOP_EVENT"],
            "top_k": 6,
        },
        core=_Core(),
        analyzer=_Analyzer(),
        provider_factory=lambda _configuration: provider,
        credential_available=True,
        per_driver_top_k=True,
    )

    grouped = seen["search"][1]
    assert grouped["per_group_top_k"] == 3
    assert grouped["group_by_driver"] is True
    assert grouped["group_by_document_type"] is True
    assert grouped["driver_ids"] == [DRIVER_A, DRIVER_B]
    assert grouped["document_types"] == ["MOVEMENT_SEGMENT", "STOP_EVENT"]
    assert result["documents"][0]["document_type"] == "STOP_EVENT"
    assert result["diagnostics"]["per_group_retrieval"] == {
        "enabled": True,
        "group_by": ["driver_id", "document_type"],
        "per_group_limit": 3,
    }
    ordinary_search.assert_not_called()


def test_search_skips_provider_when_metadata_filters_prove_empty(monkeypatch):
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", lambda *_a, **_k: 0)
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", Mock())
    provider_factory = Mock()

    result = search_retrieval(
        TEST_ID,
        {
            "query": "Покажи возможные превышения скорости",
            "corpus_id": CORPUS_ID,
            "embedding_index_id": INDEX_ID,
            "document_types": ["POSSIBLE_SPEEDING"],
        },
        core=_Core(),
        analyzer=_Analyzer(),
        provider_factory=provider_factory,
        credential_available=False,
    )

    assert result["documents"] == []
    assert result["diagnostics"]["provider_usage"]["request_count_including_retries"] == 0


def test_advanced_speeding_comparison_infers_possible_speeding_filter():
    effective, diagnostics = resolve_document_types(
        "Кто из водителей чаще превысил скорость?",
        None,
    )
    intent = classify_query_intent("Кто из водителей чаще превысил скорость?")

    assert effective == ["POSSIBLE_SPEEDING"]
    assert diagnostics["inferred_document_types"] == ["POSSIBLE_SPEEDING"]
    assert intent["mode"] == "STRUCTURED_AGGREGATION"


def test_search_rejects_freshness_change_before_returning_results(monkeypatch):
    index = _index()
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: index)
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", lambda *_a, **_k: 1)
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", lambda *_a, **_k: [_ranked_row()])

    class ChangedCore(_Core):
        def get_test(self, _test_id):
            self.test_reads += 1
            revision = 1 if self.test_reads == 1 else 2
            return {"id": TEST_ID, "status": "READY", "dataset_revision": revision}

    provider = Mock()
    provider.embed_documents.return_value = _batch()
    with pytest.raises(RetrievalError) as error:
        search_retrieval(
            TEST_ID,
            {
                "query": "движение",
                "corpus_id": CORPUS_ID,
                "embedding_index_id": INDEX_ID,
            },
            core=ChangedCore(),
            analyzer=_Analyzer(),
            provider_factory=lambda _configuration: provider,
            credential_available=True,
        )
    assert error.value.code == "INDEX_STALE"


def test_index_validation_rejects_missing_stale_and_incompatible_indexes():
    current_test = {"dataset_revision": 1}
    corpus = _corpus()
    with pytest.raises(RetrievalError) as error:
        _validate_index(None, current_test, corpus, CORPUS_ID)
    assert error.value.code == "INDEX_NOT_FOUND"

    stale = _index() | {"dataset_revision": 2}
    with pytest.raises(RetrievalError) as error:
        _validate_index(stale, current_test, corpus, CORPUS_ID)
    assert error.value.code == "INDEX_STALE"

    incompatible = _index() | {"actual_dimensions": 3}
    with pytest.raises(RetrievalError) as error:
        _validate_index(incompatible, current_test, corpus, CORPUS_ID)
    assert error.value.code == "INDEX_CONFIGURATION_INCOMPATIBLE"

    wrong_corpus = _index() | {"corpus_id": TEST_ID}
    with pytest.raises(RetrievalError) as error:
        _validate_index(wrong_corpus, current_test, corpus, CORPUS_ID)
    assert error.value.code == "INDEX_CORPUS_MISMATCH"


def test_search_reports_safe_provider_failure_without_searching(monkeypatch):
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", lambda *_a, **_k: 1)
    search = Mock()
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", search)
    with pytest.raises(RetrievalError) as error:
        search_retrieval(
            TEST_ID,
            {
                "query": "движение",
                "corpus_id": CORPUS_ID,
                "embedding_index_id": INDEX_ID,
            },
            core=_Core(),
            analyzer=_Analyzer(),
            provider_factory=lambda _configuration: SimpleProviderFailure(),
            credential_available=True,
        )
    assert error.value.code == "PROVIDER_UNAVAILABLE"
    assert search.call_count == 0


class SimpleProviderFailure:
    def embed_documents(self, _texts):
        raise EmbeddingProviderError(
            "PROVIDER_UNAVAILABLE",
            "The embedding provider is temporarily unavailable.",
        )


def test_search_rejects_invalid_provider_vector(monkeypatch):
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", lambda *_a, **_k: 1)
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", Mock())
    invalid = EmbeddingResult((0.0, 0.0), "openai", "text-embedding-3-small", 2, 1, {})
    batch = EmbeddingBatchResult((invalid,), "openai", "text-embedding-3-small", 2, 1, 1, 0, {})
    with pytest.raises(RetrievalError) as error:
        search_retrieval(
            TEST_ID,
            {
                "query": "движение",
                "corpus_id": CORPUS_ID,
                "embedding_index_id": INDEX_ID,
            },
            core=_Core(),
            analyzer=_Analyzer(),
            provider_factory=lambda _configuration: Mock(embed_documents=Mock(return_value=batch)),
            credential_available=True,
        )
    assert error.value.code == "INVALID_QUERY_EMBEDDING"


def test_configuration_checksum_excludes_volatile_filters_and_timestamps(monkeypatch):
    monkeypatch.setattr("retrieval.service.repository.get_embedding_index", lambda *_: _index())
    monkeypatch.setattr("retrieval.service.repository.count_eligible_documents", lambda *_a, **_k: 0)
    monkeypatch.setattr("retrieval.service.repository.search_exact_cosine", Mock())
    common = {
        "corpus_id": CORPUS_ID,
        "embedding_index_id": INDEX_ID,
        "top_k": 5,
    }
    first = search_retrieval(
        TEST_ID,
        {**common, "query": "движение"},
        core=_Core(),
        analyzer=_Analyzer(),
        credential_available=False,
    )
    second = search_retrieval(
        TEST_ID,
        {
            **common,
            "query": "движение за последние 7 дней",
            "driver_ids": [UUID(DRIVER_A)],
            "reference_timestamp": datetime(2026, 1, 7, 12, tzinfo=timezone.utc),
        },
        core=_Core(),
        analyzer=_Analyzer(),
        credential_available=False,
    )

    assert (
        first["retrieval_configuration"]["configuration_checksum"]
        == second["retrieval_configuration"]["configuration_checksum"]
    )
    assert "effective_filters" not in first["retrieval_configuration"]
    assert first["diagnostics"]["effective_filters"] != second["diagnostics"]["effective_filters"]


def test_request_validation_and_clarification_error_contract():
    with pytest.raises(ValidationError):
        RetrievalSearchRequest.model_validate({
            "query": "query",
            "corpus_id": CORPUS_ID,
            "embedding_index_id": INDEX_ID,
            "top_k": 101,
        })

    with patch("app.main._clients", return_value=(object(), object())):
        with patch(
            "app.main.search_retrieval",
            side_effect=RetrievalError(
                409,
                "CLARIFICATION_REQUIRED",
                "Clarify the driver.",
                {"outcome": "CLARIFICATION_REQUIRED"},
            ),
        ):
            response = TestClient(app).post(
                f"/api/v1/tests/{TEST_ID}/retrieval/search",
                json={
                    "query": "Водитель Руслан",
                    "corpus_id": CORPUS_ID,
                    "embedding_index_id": INDEX_ID,
                },
            )
    assert response.status_code == 409
    assert response.json()["code"] == "CLARIFICATION_REQUIRED"
    assert response.json()["details"]["outcome"] == "CLARIFICATION_REQUIRED"


def test_document_serializer_never_exposes_raw_vector():
    document = _serialize_document(_ranked_row() | {"rank": 1}, DRIVERS[0])
    assert "vector" not in document
    assert "embedding" not in document
    assert document["cosine_similarity"] == pytest.approx(0.9)
