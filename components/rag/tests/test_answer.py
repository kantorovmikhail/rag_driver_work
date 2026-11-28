from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.answer import (
    _aggregate_corpus_documents,
    _aggregate_events,
    _filter_event_rows,
    _overlap_seconds,
    answer_query,
)
from app.context import build_evidence_context
from app.clients import ServiceRequestError
from llm.configuration import LLMConfiguration
from llm.models import LLMProviderError
from llm.openai_provider import OpenAILLMProvider
from config import Settings


TEST_ID = "3844e05d-79bd-4a8e-bacc-797fbf48af15"
CORPUS_ID = "dd997187-6f76-58dc-ab46-d361b2570da1"
INDEX_ID = "9c334820-4953-5bbb-86c1-db729d7b6ad2"
DRIVER_A = "55a868d5-35fd-5d36-ae45-bf7621cfb72b"
DRIVER_B = "61b8e3f2-44b3-4f82-82ac-6c8c064a02e9"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeCompletions:
    def __init__(self, response=None, errors=()):
        self.response = response
        self.errors = list(errors)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return self.response


def _generation_response(content):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=23, completion_tokens=7),
        model="gpt-4o-mini-2026-01",
        _request_id="req-safe-test",
    )


def _retrieval_result(documents):
    return {
        "request_id": "retrieval-id",
        "outcome": "COMPLETED",
        "query": "Расскажи о поездке",
        "test_id": TEST_ID,
        "dataset_revision": 1,
        "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID},
        "diagnostics": {
            "eligible_document_count": len(documents),
            "returned_document_count": len(documents),
            "effective_filters": {
                "driver_ids": [],
                "document_types": [],
                "evidence_qualities": [],
                "time_range": {"start_at": None, "end_at": None},
            },
            "query_intent": {"mode": "SEMANTIC_EVIDENCE_LOOKUP"},
            "provider_usage": {"request_count_including_retries": 1},
            "timing_ms": {"total": 5.0},
        },
        "documents": documents,
    }


def _document(document_id, driver_id, content):
    return {
        "document_id": document_id,
        "driver_id": driver_id,
        "document_type": "MOVEMENT_SEGMENT",
        "title": f"Movement {document_id}",
        "content": content,
        "driver_display_name": f"Driver {driver_id[-4:]}",
        "cosine_distance": 0.1,
        "cosine_similarity": 0.9,
    }


def test_llm_configuration_rejects_unregistered_model_and_bounds_tokens():
    with pytest.raises(ValidationError):
        LLMConfiguration(model_id="unknown-model")
    with pytest.raises(ValidationError):
        LLMConfiguration(max_output_tokens=4096)


def test_openai_adapter_uses_json_mode_and_returns_safe_usage():
    fake = FakeCompletions(_generation_response(
        '{"answer":"Проверенный ответ.","citations":["D1"],"confidence":"HIGH","limitations":[]}'
    ))
    provider = OpenAILLMProvider(
        configured=Settings(openai_api_key="not-a-real-key"),
        client=SimpleNamespace(
            chat=SimpleNamespace(completions=fake),
            models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
        ),
    )

    result = provider.generate(
        [{"role": "user", "content": "вопрос"}],
        LLMConfiguration(),
    )

    assert fake.calls[0]["response_format"] == {"type": "json_object"}
    assert fake.calls[0]["max_completion_tokens"] == 512
    assert result.input_tokens == 23
    assert result.output_tokens == 7
    assert result.request_count == 1
    assert result.request_id == "req-safe-test"


def test_openai_adapter_retries_transient_failures_only_with_bounded_attempts():
    class TemporaryFailure(Exception):
        status_code = 503

    fake = FakeCompletions(_generation_response(
        '{"answer":"ok","citations":["D1"],"confidence":"LOW","limitations":[]}'
    ), errors=[TemporaryFailure()])
    waits = []
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
        sleep=waits.append,
        random_value=lambda: 0,
    )

    result = provider.generate(
        [{"role": "user", "content": "q"}],
        LLMConfiguration(retry_count=1),
    )

    assert result.retry_count == 1
    assert result.request_count == 2
    assert len(fake.calls) == 2
    assert waits == [0.4]


def test_openai_adapter_reports_unsupported_models_without_retry():
    class NotFound(Exception):
        status_code = 404

    fake = FakeCompletions(errors=[NotFound()])
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
    )
    with pytest.raises(LLMProviderError) as error:
        provider.generate(
            [{"role": "user", "content": "q"}],
            LLMConfiguration(retry_count=2),
        )
    assert error.value.code == "UNSUPPORTED_MODEL"
    assert len(fake.calls) == 1


def test_context_builder_round_robins_drivers_and_never_exceeds_budget():
    docs = [
        _document("a1", DRIVER_A, "А" * 100),
        _document("a2", DRIVER_A, "Б" * 100),
        _document("b1", DRIVER_B, "В" * 100),
        _document("b2", DRIVER_B, "Г" * 100),
    ]

    selected, diagnostics = build_evidence_context(
        "Сравни движение",
        docs,
        model_id="gpt-4o-mini",
        output_token_reserve=256,
        max_context_tokens=1200,
    )

    assert [item["driver_id"] for item in selected[:2]] == [DRIVER_A, DRIVER_B]
    assert diagnostics["context_token_count"] <= diagnostics["context_token_budget"]
    assert diagnostics["system_prompt_tokens"] > 0
    assert diagnostics["query_tokens"] > 0
    assert diagnostics["evidence_document_tokens"] >= 0
    assert diagnostics["duplicated_document_ids"] == 0
    assert [item["citation_id"] for item in selected] == [
        f"D{index}" for index in range(1, len(selected) + 1)
    ]


def test_context_builder_preserves_requested_document_type_and_driver_coverage():
    docs = [
        _document("movement-1", DRIVER_A, "Движение"),
        _document("movement-2", DRIVER_A, "Ещё движение"),
        _document("stop-1", DRIVER_A, "Остановка"),
    ]
    docs[2]["document_type"] = "STOP_EVENT"

    selected, diagnostics = build_evidence_context(
        "Опиши движение и остановки",
        docs,
        model_id="gpt-4o-mini",
        output_token_reserve=256,
        expected_driver_ids=[DRIVER_A, DRIVER_B],
        expected_document_types=["MOVEMENT_SEGMENT", "STOP_EVENT"],
    )

    assert [item["document_type"] for item in selected[:2]] == [
        "MOVEMENT_SEGMENT",
        "STOP_EVENT",
    ]
    assert diagnostics["coverage_missing_driver_ids"] == [DRIVER_B]
    assert diagnostics["coverage_missing_document_types"] == []

    _, empty_diagnostics = build_evidence_context(
        "q",
        docs,
        model_id="gpt-4o-mini",
        output_token_reserve=16000,
        expected_driver_ids=[DRIVER_A, DRIVER_B],
        expected_document_types=["MOVEMENT_SEGMENT", "STOP_EVENT"],
    )
    assert empty_diagnostics["coverage_missing_driver_ids"] == [DRIVER_A, DRIVER_B]
    assert empty_diagnostics["coverage_missing_document_types"] == [
        "MOVEMENT_SEGMENT",
        "STOP_EVENT",
    ]


def test_half_open_event_filter_and_duration_clipping():
    start = NOW
    end = datetime(2026, 1, 1, 1, tzinfo=timezone.utc)
    rows = [
        {"event_id": "inside", "started_at": start.isoformat(), "ended_at": end.isoformat()},
        {"event_id": "before", "started_at": "2025-12-31T23:00:00+00:00", "ended_at": start.isoformat()},
        {"event_id": "after", "started_at": end.isoformat(), "ended_at": "2026-01-01T02:00:00+00:00"},
    ]
    filters = {
        "driver_ids": [],
        "evidence_qualities": [],
        "time_range": {"start_at": start.isoformat(), "end_at": end.isoformat()},
    }

    matching = _filter_event_rows(rows, filters)

    assert [row["event_id"] for row in matching] == ["inside"]
    assert _overlap_seconds(rows[0], filters["time_range"]) == 3600


def test_structured_aggregation_cites_complete_analyzer_enumeration():
    retrieval = _retrieval_result([])
    retrieval["diagnostics"]["query_intent"] = {
        "mode": "STRUCTURED_AGGREGATION"
    }
    retrieval["diagnostics"]["effective_filters"]["time_range"] = {
        "start_at": None,
        "end_at": None,
    }
    rows = [{
        "event_id": "event-1",
        "driver_id": DRIVER_A,
        "started_at": "2026-01-01T00:00:00+00:00",
        "ended_at": "2026-01-01T00:05:00+00:00",
        "duration_seconds": 300,
        "distance_meters": 1500,
    }]

    result = _aggregate_events(
        "answer-id",
        {"query": "Сколько движений?", "corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID},
        retrieval,
        "analysis-run",
        ["MOVEMENT"],
        rows,
        "distance",
    )

    assert result["outcome"] == "COMPLETED"
    assert result["citations"][0]["event_ids"] == ["event-1"]
    assert result["citations"][0]["value"] == 1500
    assert result["diagnostics"]["generation"]["request_count_including_retries"] == 0
    assert any("Top-K" in item for item in result["limitations"])


def test_answer_enumerates_analyzer_events_for_exact_mileage_without_generation(monkeypatch):
    retrieval = _retrieval_result([])
    retrieval.update({
        "request_id": "unused-retrieval-id",
        "test_id": TEST_ID,
        "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID},
    })
    retrieval["diagnostics"].update({
        "eligible_document_count": 1,
        "query_intent": {"mode": "STRUCTURED_AGGREGATION"},
        "effective_filters": {
            "driver_ids": [DRIVER_A],
            "document_types": ["MOVEMENT_SEGMENT"],
            "evidence_qualities": ["HIGH"],
            "time_range": {"start_at": None, "end_at": None},
        },
    })
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: retrieval)
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    event_api = Mock(return_value=[{
        "event_id": "event-1",
        "driver_id": DRIVER_A,
        "event_type": "MOVEMENT",
        "evidence_quality": "HIGH",
        "started_at": "2026-01-01T00:00:00+00:00",
        "ended_at": "2026-01-01T00:05:00+00:00",
        "duration_seconds": 300,
        "distance_meters": 1250,
    }])
    analyzer = Mock(
        find_corpus=Mock(return_value={"analysis_run_id": "330b4427-238d-4c8f-a5ef-90aa8d8a4c10"}),
        list_run_events=event_api,
    )
    unused_provider = Mock()

    result = answer_query(
        TEST_ID,
        {
            "query": "Сколько километров проехал водитель?",
            "corpus_id": CORPUS_ID,
            "embedding_index_id": INDEX_ID,
            "query_mode": "advanced",
        },
        core=Mock(),
        analyzer=analyzer,
        provider=unused_provider,
    )

    assert result["outcome"] == "COMPLETED"
    assert "1.25 км" in result["answer"]
    assert result["citations"][0]["event_ids"] == ["event-1"]
    assert result["diagnostics"]["execution_path"] == "structured_analyzer_calculation"
    assert event_api.call_args.kwargs["event_type"] == "MOVEMENT"
    unused_provider.generate.assert_not_called()


def test_distance_aggregation_declines_partially_overlapping_events():
    retrieval = _retrieval_result([])
    retrieval["diagnostics"]["effective_filters"]["time_range"] = {
        "start_at": "2026-01-01T00:00:00+00:00",
        "end_at": "2026-01-01T01:00:00+00:00",
    }
    row = {
        "event_id": "event-partial",
        "started_at": "2025-12-31T23:55:00+00:00",
        "ended_at": "2026-01-01T00:05:00+00:00",
        "distance_meters": 1000,
    }

    result = _aggregate_events(
        "answer-id",
        {"query": "Сколько километров?", "corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID},
        retrieval,
        "analysis-run",
        ["MOVEMENT"],
        [row],
        "distance",
    )

    assert result["outcome"] == "INSUFFICIENT_EVIDENCE"
    assert "частично" in result["answer"]
    assert result["citations"] == []


def test_answer_uses_cited_evidence_and_saves_history(monkeypatch):
    document = _document("doc-1", DRIVER_A, "Водитель проехал 12 км по трассе.")
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: _retrieval_result([document]))
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    fake = FakeCompletions(_generation_response(
        '{"answer":"По документу водитель проехал 12 км.","citations":["D1"],"confidence":"MEDIUM","limitations":[]}'
    ))
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
    )

    result = answer_query(
        TEST_ID,
        {"query": "Расскажи о поездке"},
        core=Mock(),
        analyzer=Mock(),
        provider=provider,
    )

    assert result["answer"].startswith("По документу")
    assert result["citations"][0]["document_id"] == "doc-1"
    assert result["diagnostics"]["generation"]["request_count_including_retries"] == 1
    assert result["diagnostics"]["timing_ms"]["answer_total"] >= 0
    assert result["diagnostics"]["timing_ms"]["total_backend"] >= 0
    assert "context_construction" in result["diagnostics"]["timing_ms"]
    assert "local_token_counting" in result["diagnostics"]["timing_ms"]
    supplied = json.loads(fake.calls[0]["messages"][1]["content"])["evidence"]
    assert result["diagnostics"]["context"]["evidence"] == supplied
    assert result["diagnostics"]["retrieved_documents"][0]["document_id"] == "doc-1"
    assert result["diagnostics"]["execution_path"] == "semantic_search_and_llm"


def test_answer_reports_missing_driver_and_document_type_coverage(monkeypatch):
    retrieval = _retrieval_result([_document("movement-1", DRIVER_A, "Движение водителя.")])
    retrieval["diagnostics"]["effective_filters"].update({
        "driver_ids": [DRIVER_A, DRIVER_B],
        "document_types": ["MOVEMENT_SEGMENT", "STOP_EVENT"],
    })
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: retrieval)
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    fake = FakeCompletions(_generation_response(
        '{"answer":"В доказательствах представлены поездки водителя.","citations":["D1"],'
        '"confidence":"HIGH","limitations":[]}'
    ))
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
    )

    result = answer_query(
        TEST_ID,
        {"query": "Опиши движение и остановки водителей"},
        core=Mock(),
        analyzer=Mock(),
        provider=provider,
    )

    user_message = json.loads(fake.calls[0]["messages"][1]["content"])
    assert user_message["evidence_coverage"] == {
        "requested_document_types": ["MOVEMENT_SEGMENT", "STOP_EVENT"],
        "missing_document_types_in_top_k": ["STOP_EVENT"],
        "missing_driver_ids_in_top_k": [DRIVER_B],
        "complete_dataset_enumerated": False,
    }
    assert result["confidence"] == "LOW"
    assert any("STOP_EVENT" in item for item in result["limitations"])
    assert any("Top-K" in item for item in result["limitations"])


@pytest.mark.parametrize("query, generated_answer, expected", [
    ("Опиши возможные превышения скорости", "Максим превысил скорость на этом участке.", "В найденных документах"),
    ("Describe possible speeding", "The driver was speeding.", "The retrieved documents"),
    ("Опиши превышения", "Водитель не превысил скорость, но другой водитель превысил скорость.", "В найденных документах"),
])
def test_answer_falls_back_for_unsupported_speeding(monkeypatch, query, generated_answer, expected):
    document = _document("doc-1", DRIVER_A, "Maximum reliable speed 85.2 km/h; road limit 140 km/h.")
    retrieval = _retrieval_result([document])
    retrieval["diagnostics"]["eligible_document_count"] = 1404
    monkeypatch.setattr("app.answer.search_retrieval", Mock(return_value=retrieval))
    saved = []
    monkeypatch.setattr("app.answer.history.save_answer", lambda test_id, result: saved.append(json.loads(json.dumps(result))))
    fake = FakeCompletions(_generation_response(json.dumps({
        "answer": generated_answer, "citations": ["D1"], "confidence": "MEDIUM", "limitations": [],
    })))
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
    )

    result = answer_query(TEST_ID, {"query": query}, core=Mock(), analyzer=Mock(), provider=provider)

    assert result["outcome"] == "INSUFFICIENT_EVIDENCE"
    assert result["answer"].startswith(expected)
    assert generated_answer not in result["answer"]
    assert result["citations"] == []
    assert result["confidence"] == "LOW"
    assert "Top-K" in result["limitations"][0]
    diagnostics = result["diagnostics"]
    assert diagnostics["execution_path"] == "semantic_search_llm_grounding_fallback"
    assert diagnostics["grounding_fallback"]["code"] == "UNSUPPORTED_SPEEDING_CLAIM"
    assert diagnostics["grounding_fallback"]["cited_document_types"] == ["MOVEMENT_SEGMENT"]
    assert diagnostics["provider_usage"]["request_count_including_retries"] == 1
    assert diagnostics["generation"]["input_tokens"] == 23
    assert diagnostics["generation"]["output_tokens"] == 7
    assert diagnostics["retrieved_documents"][0]["document_id"] == "doc-1"
    assert diagnostics["context"]["evidence"][0]["document_id"] == "doc-1"
    assert len(fake.calls) == 1
    assert saved[0]["diagnostics"]["grounding_fallback"] == diagnostics["grounding_fallback"]
    assert saved[0]["diagnostics"]["timing_ms"]["freshness_revalidation"] >= 0
    assert saved[0]["diagnostics"]["timing_ms"]["llm_provider_request"] >= 0
    assert generated_answer not in json.dumps(saved[0], ensure_ascii=False)


@pytest.mark.parametrize("answer", [
    "В найденных документах недостаточно доказательств превышения скорости.",
    "В найденных документах нет данных о возможном превышении скорости.",
    "The retrieved documents do not provide sufficient evidence of possible speeding events.",
    "This does not prove that speeding did not occur.",
])
def test_speeding_evidence_limitation_is_not_rejected(monkeypatch, answer):
    document = _document("doc-1", DRIVER_A, "Ordinary movement.")
    monkeypatch.setattr("app.answer.search_retrieval", Mock(return_value=_retrieval_result([document])))
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    fake = FakeCompletions(_generation_response(json.dumps({
        "answer": answer, "citations": ["D1"], "confidence": "LOW", "limitations": [],
    })))
    result = answer_query(
        TEST_ID, {"query": "speeding"}, core=Mock(), analyzer=Mock(),
        provider=OpenAILLMProvider(client=SimpleNamespace(chat=SimpleNamespace(completions=fake))),
    )
    assert result["outcome"] == "COMPLETED"
    assert result["answer"] == answer
    assert "grounding_fallback" not in result["diagnostics"]


def test_speeding_claim_with_cited_possible_speeding_evidence_is_usable(monkeypatch):
    document = _document("speed-1", DRIVER_A, "Possible speeding event.")
    document["document_type"] = "POSSIBLE_SPEEDING"
    monkeypatch.setattr("app.answer.search_retrieval", Mock(return_value=_retrieval_result([document])))
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    fake = FakeCompletions(_generation_response(
        '{"answer":"Обнаружен случай возможного превышения скорости.","citations":["D1"],'
        '"confidence":"LOW","limitations":[]}'
    ))
    result = answer_query(
        TEST_ID, {"query": "Опиши превышения"}, core=Mock(), analyzer=Mock(),
        provider=OpenAILLMProvider(client=SimpleNamespace(chat=SimpleNamespace(completions=fake))),
    )
    assert result["outcome"] == "COMPLETED"
    assert result["citations"][0]["document_type"] == "POSSIBLE_SPEEDING"


def test_generation_provider_failure_is_not_grounding_fallback(monkeypatch):
    monkeypatch.setattr("app.answer.search_retrieval", Mock(return_value=_retrieval_result([
        _document("doc-1", DRIVER_A, "Movement.")
    ])))
    save = Mock()
    monkeypatch.setattr("app.answer.history.save_answer", save)
    provider = Mock()
    provider.generate.side_effect = LLMProviderError("PROVIDER_UNAVAILABLE", "Provider unavailable")
    with pytest.raises(Exception) as error:
        answer_query(TEST_ID, {"query": "Speeding?"}, core=Mock(), analyzer=Mock(), provider=provider)
    assert getattr(error.value, "code", None) == "PROVIDER_UNAVAILABLE"
    save.assert_not_called()


def test_possible_speeding_aggregation_includes_zero_and_ties():
    retrieval = _retrieval_result([])
    retrieval["diagnostics"]["query_intent"] = {
        "mode": "STRUCTURED_AGGREGATION"
    }
    retrieval["diagnostics"]["effective_filters"].update({
        "driver_ids": [DRIVER_A, DRIVER_B],
        "document_types": ["POSSIBLE_SPEEDING"],
    })
    analyzer = Mock()
    analyzer.list_corpus_documents.return_value = [
        {
            "document_id": "speed-1",
            "driver_id": DRIVER_A,
            "driver_code": "DR-001",
            "driver_display_name": "Driver A",
            "source_event_ids": ["event-1"],
            "source_interval_ids": ["interval-1"],
            "started_at": "2026-01-01T00:00:00+00:00",
            "ended_at": "2026-01-01T00:01:00+00:00",
        },
        {
            "document_id": "speed-2",
            "driver_id": DRIVER_A,
            "driver_code": "DR-001",
            "driver_display_name": "Driver A",
            "source_event_ids": ["event-2"],
            "source_interval_ids": ["interval-2"],
            "started_at": "2026-01-01T00:02:00+00:00",
            "ended_at": "2026-01-01T00:03:00+00:00",
        },
    ]
    core = Mock()
    core.get_drivers.return_value = {
        "test_id": TEST_ID,
        "dataset_revision": 1,
        "drivers": [
            {"driver_id": DRIVER_A, "driver_code": "DR-001", "display_name": "Driver A"},
            {"driver_id": DRIVER_B, "driver_code": "DR-002", "display_name": "Driver B"},
        ],
    }

    result = _aggregate_corpus_documents(
        "answer-id",
        {"query": "Кто из водителей чаще превышал скорость?", "query_mode": "advanced", "corpus_id": CORPUS_ID, "embedding_index_id": INDEX_ID},
        retrieval,
        analyzer,
        core,
        "analysis-run",
        "POSSIBLE_SPEEDING",
    )
    counts = result["citations"][0]["per_driver_event_counts"]
    by_id = {item["driver_id"]: item["count"] for item in counts}
    assert by_id == {DRIVER_A: 2, DRIVER_B: 0}
    assert result["citations"][0]["complete_source_enumerated"] is True
    assert result["diagnostics"]["execution_path"] == "structured_analyzer_calculation"


def test_possible_speeding_aggregation_does_not_hide_directory_failure():
    retrieval = _retrieval_result([])
    analyzer = Mock()
    analyzer.list_corpus_documents.return_value = []
    core = Mock()
    core.get_drivers.side_effect = ServiceRequestError(503, "DEPENDENCY_UNAVAILABLE", "Core unavailable.")
    with pytest.raises(Exception) as error:
        _aggregate_corpus_documents(
            "answer-id", {"query": "speeding", "query_mode": "advanced"},
            retrieval, analyzer, core, "analysis-run", "POSSIBLE_SPEEDING",
        )
    assert getattr(error.value, "code", None) == "DEPENDENCY_UNAVAILABLE"


def test_non_speeding_document_aggregation_preserves_source_ids():
    retrieval = _retrieval_result([])
    analyzer = Mock()
    analyzer.list_corpus_documents.return_value = [{
        "document_id": "doc-1", "driver_id": DRIVER_A, "source_event_ids": ["event-1"],
    }]
    result = _aggregate_corpus_documents(
        "answer-id", {"query": "city", "query_mode": "advanced"},
        retrieval, analyzer, Mock(), "analysis-run", "CITY_VISIT",
    )
    assert result["citations"][0]["source_event_ids"] == ["event-1"]


def test_answer_rejects_unknown_model_citations_and_short_circuits_empty_evidence(monkeypatch):
    document = _document("doc-1", DRIVER_A, "Событие GPS.")
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: _retrieval_result([document]))
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    fake = FakeCompletions(_generation_response(
        '{"answer":"Ответ","citations":["D999"],"confidence":"LOW","limitations":[]}'
    ))
    provider = OpenAILLMProvider(
        client=SimpleNamespace(chat=SimpleNamespace(completions=fake)),
    )
    with pytest.raises(Exception) as error:
        answer_query(
            TEST_ID,
            {"query": "Расскажи"},
            core=Mock(),
            analyzer=Mock(),
            provider=provider,
        )
    assert getattr(error.value, "code", None) == "INVALID_GENERATION_CITATIONS"

    no_evidence = _retrieval_result([])
    no_evidence["diagnostics"]["eligible_document_count"] = 0
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: no_evidence)
    unused_provider = Mock()
    result = answer_query(
        TEST_ID,
        {"query": "Нет документов"},
        core=Mock(),
        analyzer=Mock(),
        provider=unused_provider,
    )
    unused_provider.generate.assert_not_called()
    assert result["outcome"] == "NO_EVIDENCE"


def test_answer_reports_empty_search_results_without_claiming_dataset_is_empty(monkeypatch):
    retrieval = _retrieval_result([])
    retrieval["diagnostics"]["eligible_document_count"] = 4
    monkeypatch.setattr("app.answer.search_retrieval", lambda *args, **kwargs: retrieval)
    monkeypatch.setattr("app.answer.history.save_answer", Mock())
    provider = Mock()
    result = answer_query(TEST_ID, {"query": "Were there any stops?"}, core=Mock(), analyzer=Mock(), provider=provider)
    assert result["outcome"] == "NO_EVIDENCE"
    assert result["answer"] == "No matching evidence was retrieved from the published documents."
    assert result["citations"] == []
    provider.generate.assert_not_called()
