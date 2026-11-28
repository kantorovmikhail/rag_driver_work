from html.parser import HTMLParser
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from app.main import app
from retrieval.service import RetrievalError
from test_retrieval import CORPUS_ID, DRIVERS, INDEX_ID, TEST_ID, _corpus, _index


def _setup(monkeypatch, indexes=None):
    test = {"id": TEST_ID, "name": "DEMO_Mixed", "status": "READY", "dataset_revision": 1}
    core = Mock()
    core.list_tests.return_value = [test]
    core.get_test.return_value = test
    core.get_drivers.return_value = {"drivers": DRIVERS}
    analyzer = Mock()
    analyzer.list_corpora.return_value = [_corpus()]
    monkeypatch.setattr("app.main._clients", lambda: (core, analyzer))
    monkeypatch.setattr(
        "app.main.repository.list_embedding_indexes",
        lambda *_: indexes if indexes is not None else [_index()],
    )
    monkeypatch.setattr("app.main.history.list_answers", lambda *_: [])
    return TestClient(app)


def test_assistant_selects_single_compatible_source_and_preserves_question(monkeypatch):
    client = _setup(monkeypatch)
    response = client.get("/assistant", params={"test_id": TEST_ID, "question": "Where did the vehicle move?"})
    assert response.status_code == 200
    assert f'value="{CORPUS_ID}:{INDEX_ID}" selected' in response.text
    assert "Where did the vehicle move?" in response.text
    assert "Advanced settings" in response.text
    assert "Ask Assistant" in response.text


def test_optional_filters_are_empty_and_defaults_are_explained(monkeypatch):
    class FormInspector(HTMLParser):
        def __init__(self):
            super().__init__()
            self.select = None
            self.selected = {}
            self.dates = {}

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "select":
                self.select = attrs.get("name")
                self.selected[self.select] = []
            elif tag == "option" and self.select and "selected" in attrs:
                self.selected[self.select].append(attrs.get("value"))
            elif tag == "input" and attrs.get("type") == "date":
                self.dates[attrs["name"]] = attrs.get("value")

        def handle_endtag(self, tag):
            if tag == "select":
                self.select = None

    client = _setup(monkeypatch)
    for path in ("/assistant", "/retrieval"):
        response = client.get(path, params={"test_id": TEST_ID})
        parser = FormInspector()
        parser.feed(response.text)
        assert parser.selected["query_mode"] == ["semantic"]
        for field in ("driver_ids", "document_types", "evidence_qualities"):
            assert parser.selected[field] == []
        assert parser.dates == {"start_date": "", "end_date": ""}
        for label in ("All drivers", "All document types", "Any reliability level"):
            assert label in response.text


def test_unicode_errors_are_understandable_and_technical_details_collapsed(monkeypatch):
    client = _setup(monkeypatch)
    monkeypatch.setattr("app.main.answer_query", Mock(side_effect=RetrievalError(
        409, "CLARIFICATION_REQUIRED", "Check the driver name.", {"name": "Несуществующий"},
    )))
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "водитель Несуществующий", "top_k": "5",
    })
    assert response.status_code == 200
    assert "Check the driver name." in response.text
    assert "<details>\n    <summary>Technical error details</summary>" in response.text
    assert "Несуществующий" in response.text
    assert "\\u041d" not in response.text


def test_assistant_requires_selection_when_sources_are_ambiguous(monkeypatch):
    second = {**_index(), "embedding_index_id": "88888888-8888-4888-8888-888888888888"}
    client = _setup(monkeypatch, [_index(), second])
    response = client.get("/assistant", params={"test_id": TEST_ID})
    assert response.status_code == 200
    assert "More than one current search source is available" in response.text
    assert 'class="advanced-settings" open' in response.text
    assert f'value="{CORPUS_ID}:{INDEX_ID}" selected' not in response.text


def test_assistant_never_selects_or_submits_stale_or_incompatible_index(monkeypatch):
    index = {**_index(), "vector_count": 1}
    client = _setup(monkeypatch, [index])
    answer = Mock()
    monkeypatch.setattr("app.main.answer_query", answer)
    response = client.get("/assistant", params={"test_id": TEST_ID})
    assert response.status_code == 200
    assert "No current published collection has a compatible ready vector index" in response.text
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID,
        "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "What happened?",
        "top_k": "5",
    })
    assert response.status_code == 200
    assert "no longer current or compatible" in response.text
    answer.assert_not_called()


def test_assistant_rejects_an_unsupported_embedding_model(monkeypatch):
    index = _index()
    index["model_id"] = "unsupported-model"
    index["effective_configuration"]["model_id"] = "unsupported-model"
    client = _setup(monkeypatch, [index])
    response = client.get("/assistant", params={"test_id": TEST_ID})
    assert response.status_code == 200
    assert "No current published collection has a compatible ready vector index" in response.text


def test_assistant_renders_real_diagnostics_and_submits_filters(monkeypatch):
    client = _setup(monkeypatch)
    evidence = {
        "citation_id": "D1", "document_id": "document-1", "document_type": "MOVEMENT_SEGMENT",
        "title": "Movement", "content": "Vehicle moved.", "driver_display_name": "Test driver",
        "cosine_similarity": 0.75,
    }
    result = {
        "request_id": "request-1", "test_id": TEST_ID, "query": "What happened?",
        "outcome": "COMPLETED",
        "answer": "The vehicle moved. [D1]\n\n- First stop\n- Next stop\n\n| Place | Event |\n| --- | --- |\n| A | Stop |\n\n<script>alert(1)</script>\n\n[bad](javascript:alert(1))",
        "confidence": "HIGH",
        "citations": [evidence], "limitations": [],
        "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID, "model_id": "text-embedding-3-small"},
        "diagnostics": {
            "execution_path": "semantic_search_and_llm",
            "provider_usage": {"request_count_including_retries": 1, "reported_tokens": 8},
            "eligible_document_count": 1, "returned_document_count": 1,
            "retrieved_documents": [{**evidence, "rank": 1}],
            "context": {"evidence": [evidence], "context_token_count": 20},
            "generation": {"provider_id": "openai", "actual_model_id": "test-model", "input_tokens": 20, "output_tokens": 5},
            "timing_ms": {"query_embedding": 1, "database_search": 2, "answer_total": 3},
        },
    }
    answer = Mock(return_value=result)
    monkeypatch.setattr("app.main.answer_query", answer)
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "What happened?", "top_k": "5", "document_types": "MOVEMENT_SEGMENT",
    })
    assert response.status_code == 200
    assert "How this answer was generated" in response.text
    assert "Vehicle movement" in response.text
    assert "0.7500" in response.text
    assert "Vehicle moved." in response.text
    assert "Full evidence supplied to the model" in response.text
    assert '<a href="#source-1">D1</a>' in response.text
    assert '<details class="source-card" id="source-1">' in response.text
    assert "<table>" in response.text and "<ul>" in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert 'href="javascript:' not in response.text
    assert '"document_id": "document-1"' in response.text
    assert "test-model" in response.text
    assert answer.call_args.args[1]["document_types"] == ["MOVEMENT_SEGMENT"]


@pytest.mark.parametrize(("start", "end", "expected_start", "expected_end"), [
    ("", "", None, None),
    ("2026-01-05", "", "2026-01-05T00:00:00+05:00", None),
    ("", "2026-01-07", None, "2026-01-08T00:00:00+05:00"),
    ("2026-01-05", "2026-01-07", "2026-01-05T00:00:00+05:00", "2026-01-08T00:00:00+05:00"),
])
def test_actual_answer_form_accepts_empty_and_valid_date_filters(monkeypatch, start, end, expected_start, expected_end):
    client = _setup(monkeypatch)
    answer = Mock(side_effect=RetrievalError(503, "TEST_PROVIDER", "Provider unavailable."))
    monkeypatch.setattr("app.main.answer_query", answer)
    question = "What observed stops are described for DR-003?"
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": question, "query_mode": "semantic", "top_k": "5",
        "start_date": start, "end_date": end,
        "driver_ids": "", "document_types": "", "evidence_qualities": "",
    })
    assert response.status_code == 200 and "text/html" in response.headers["content-type"]
    assert question in response.text and "DEMO_Mixed" in response.text
    assert "Provider unavailable." in response.text
    payload = answer.call_args.args[1]
    assert payload["driver_ids"] is None and payload["document_types"] is None
    assert payload["evidence_qualities"] is None and payload["query_mode"] == "semantic"
    interval = payload.get("time_range")
    if expected_start is None and expected_end is None:
        assert interval is None
    else:
        assert interval["start_at"] == (datetime.fromisoformat(expected_start) if expected_start else None)
        assert interval["end_at"] == (datetime.fromisoformat(expected_end) if expected_end else None)


@pytest.mark.parametrize(("start", "end", "message"), [
    ("2026-02-30", "", "Enter valid dates"),
    ("", "2026-01", "Enter valid dates"),
    ("2026-01-08", "2026-01-07", "start date must not be after"),
    ("", "9999-12-31", "end date must be valid"),
])
def test_answer_form_rejects_bad_dates_in_html_and_preserves_input(monkeypatch, start, end, message):
    client = _setup(monkeypatch)
    answer = Mock()
    monkeypatch.setattr("app.main.answer_query", answer)
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "Where did DR-003 stop?", "top_k": "5", "query_mode": "advanced",
        "start_date": start, "end_date": end, "document_types": "STOP_EVENT",
    })
    assert response.status_code == 200 and "text/html" in response.headers["content-type"]
    assert message in response.text
    assert "Where did DR-003 stop?" in response.text and "DEMO_Mixed" in response.text
    assert 'value="advanced" selected' in response.text and 'value="STOP_EVENT" selected' in response.text
    assert '<summary>Technical error details</summary>' in response.text
    answer.assert_not_called()


def test_assistant_submission_script_has_loading_and_retry_guards():
    script = (Path(__file__).parents[1] / "app/static/assistant.js").read_text()
    assert 'event.preventDefault()' in script
    assert "if (submitting) return" in script
    assert "askButton.disabled = true" in script
    assert "loading.hidden = false" in script
    assert "finally {" in script and "loading.hidden = true" in script
    assert "AbortController" in script and 'error.name === "AbortError"' in script


def test_rendered_form_default_fields_are_submitted_without_filters(monkeypatch):
    class SuccessfulControls(HTMLParser):
        def __init__(self):
            super().__init__()
            self.in_form = False
            self.select = None
            self.values = {}

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "form" and attrs.get("action") == "/ui/answers":
                self.in_form = True
            elif self.in_form and tag == "select":
                self.select = attrs.get("name")
            elif self.in_form and tag == "option" and self.select and "selected" in attrs:
                self.values[self.select] = attrs.get("value", "")
            elif self.in_form and tag == "input" and attrs.get("name"):
                self.values[attrs["name"]] = attrs.get("value", "")

        def handle_endtag(self, tag):
            if tag == "select":
                self.select = None
            elif tag == "form" and self.in_form:
                self.in_form = False

    client = _setup(monkeypatch)
    page = client.get("/assistant", params={"test_id": TEST_ID})
    controls = SuccessfulControls()
    controls.feed(page.text)
    controls.values["query"] = "What observed stops are described for DR-003?"
    assert controls.values["start_date"] == controls.values["end_date"] == ""
    answer = Mock(side_effect=RetrievalError(503, "TEST_PROVIDER", "Provider unavailable."))
    monkeypatch.setattr("app.main.answer_query", answer)
    response = client.post("/ui/answers", data=controls.values)
    assert response.status_code == 200 and "Provider unavailable." in response.text
    assert answer.call_args.args[1]["time_range"] is None


def test_form_explicit_filters_are_preserved_and_invalid_filter_rejected(monkeypatch):
    client = _setup(monkeypatch)
    answer = Mock(side_effect=RetrievalError(503, "TEST_PROVIDER", "Provider unavailable."))
    monkeypatch.setattr("app.main.answer_query", answer)
    payload = {
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "What happened?", "top_k": "5", "driver_ids": DRIVERS[0]["driver_id"],
        "document_types": "STOP_EVENT", "evidence_qualities": "HIGH",
    }
    response = client.post("/ui/answers", data=payload)
    assert response.status_code == 200
    filtered = answer.call_args.args[1]
    assert str(filtered["driver_ids"][0]) == DRIVERS[0]["driver_id"]
    assert filtered["document_types"] == ["STOP_EVENT"] and filtered["evidence_qualities"] == ["HIGH"]
    answer.reset_mock()
    response = client.post("/ui/answers", data={**payload, "driver_ids": "invalid"})
    assert response.status_code == 200 and "Check the question and advanced settings" in response.text
    assert "text/html" in response.headers["content-type"]
    answer.assert_not_called()


def test_public_json_api_still_rejects_empty_time_range_string(monkeypatch):
    client = _setup(monkeypatch)
    response = client.post(f"/api/v1/tests/{TEST_ID}/answers", json={
        "query": "What happened?", "corpus_id": CORPUS_ID,
        "embedding_index_id": INDEX_ID, "time_range": {"start_at": ""},
    })
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_FAILED"


def test_no_evidence_is_rendered_as_answer_not_error(monkeypatch):
    client = _setup(monkeypatch)
    result = {
        "request_id": "request-3", "test_id": TEST_ID, "query": "Any signal gaps?",
        "outcome": "NO_EVIDENCE", "answer": "No matching evidence was retrieved.",
        "confidence": "HIGH", "citations": [], "limitations": [],
        "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID, "model_id": "text-embedding-3-small"},
        "diagnostics": {
            "execution_path": "semantic_search_without_llm",
            "provider_usage": {"request_count_including_retries": 0, "reported_tokens": None},
            "eligible_document_count": 0, "returned_document_count": 0,
            "retrieved_documents": [], "context": {},
            "generation": {"provider_id": None, "input_tokens": None},
            "timing_ms": {"query_embedding": 0, "database_search": 0, "answer_total": 1},
        },
    }
    monkeypatch.setattr("app.main.answer_query", Mock(return_value=result))
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "Any signal gaps?", "start_date": "", "end_date": "",
    })
    assert response.status_code == 200
    assert "No matching evidence was retrieved." in response.text
    assert "No source documents were available" in response.text
    assert "We could not prepare an answer" not in response.text


def test_grounding_fallback_is_not_attributed_to_model(monkeypatch):
    client = _setup(monkeypatch)
    result = {
        "request_id": "request-4", "test_id": TEST_ID, "query": "Any speeding?",
        "outcome": "INSUFFICIENT_EVIDENCE",
        "answer": "The retrieved documents do not provide sufficient evidence.",
        "confidence": "LOW", "citations": [], "limitations": [],
        "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID, "model_id": "text-embedding-3-small"},
        "diagnostics": {
            "execution_path": "semantic_search_llm_grounding_fallback",
            "provider_usage": {"request_count_including_retries": 1, "reported_tokens": 10},
            "eligible_document_count": 5, "returned_document_count": 1,
            "retrieved_documents": [], "context": {},
            "generation": {"provider_id": "openai", "actual_model_id": "model",
                           "input_tokens": 23, "output_tokens": 7},
            "grounding_fallback": {"code": "UNSUPPORTED_SPEEDING_CLAIM", "message": "Unsupported claim."},
            "timing_ms": {"query_embedding": 1, "database_search": 1, "answer_total": 2},
        },
    }
    monkeypatch.setattr("app.main.answer_query", Mock(return_value=result))
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "Any speeding?",
    })
    assert response.status_code == 200
    assert "The retrieved documents do not provide sufficient evidence." in response.text
    assert "deterministic evidence limitation" in response.text
    assert "UNSUPPORTED_SPEEDING_CLAIM" in response.text
    assert "model generated this response" not in response.text


def test_assistant_renders_structured_path_without_claiming_vector_search(monkeypatch):
    client = _setup(monkeypatch)
    result = {
        "request_id": "request-2", "test_id": TEST_ID, "query": "How many?",
        "outcome": "COMPLETED", "answer": "One event.", "confidence": "HIGH",
        "citations": [{"citation_id": "S1", "source_type": "ANALYZER_EVENTS", "event_count": 1}],
        "limitations": [], "corpus": {"corpus_id": CORPUS_ID},
        "embedding_index": {"embedding_index_id": INDEX_ID, "model_id": "text-embedding-3-small"},
        "diagnostics": {
            "execution_path": "structured_analyzer_calculation",
            "provider_usage": {"request_count_including_retries": 0},
            "eligible_document_count": 1, "returned_document_count": 0,
            "retrieved_documents": [], "context": {},
            "generation": {"provider_id": None, "input_tokens": None},
            "timing_ms": {"query_embedding": 0, "database_search": 0, "answer_total": 2},
        },
    }
    monkeypatch.setattr("app.main.answer_query", Mock(return_value=result))
    response = client.post("/ui/answers", data={
        "test_id": TEST_ID, "source_selection": f"{CORPUS_ID}:{INDEX_ID}",
        "query": "How many?", "top_k": "5",
    })
    assert response.status_code == 200
    assert "Query embedding, vector search, and LLM generation were not used" in response.text
    assert "No language model was used" in response.text
