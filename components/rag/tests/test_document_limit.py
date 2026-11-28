from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import app, settings
from embeddings.batching import InputLimitError, tokenize_documents
from embeddings.configuration import EmbeddingConfiguration


TEST_ID = "00000000-0000-4000-8000-000000000001"
CORPUS_ID = "00000000-0000-4000-8000-000000000002"


def setup_services(monkeypatch, count, limit):
    test = {"id": TEST_ID, "name": "Test", "status": "READY", "dataset_revision": 1}
    corpus = {
        "corpus_id": CORPUS_ID,
        "status": "PUBLISHED",
        "dataset_revision": 1,
        "document_count": count,
        "corpus_valid": True,
        "corpus_checksum": "a" * 64,
    }
    core = Mock()
    core.get_test.return_value = test
    core.list_tests.return_value = [test]
    core.create_job.return_value = {"id": "job"}
    core.register_embedding_run.return_value = {
        "reused": True, "embedding_run_id": "run", "status": "COMPLETED"
    }
    analyzer = Mock()
    analyzer.find_corpus.return_value = corpus
    analyzer.list_corpora.return_value = [corpus]
    monkeypatch.setattr("app.main._clients", lambda: (core, analyzer))
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "embedding_max_documents", limit)
    monkeypatch.setattr("app.main.repository.list_embedding_indexes", lambda *_: [])
    monkeypatch.setattr("app.main.repository.list_embedding_runs", lambda *_, **__: ([], 0))
    return TestClient(app), core


@pytest.mark.parametrize(
    ("count", "limit", "expected_status"),
    [(9, 10, 202), (10, 10, 202), (11, 10, 422), (1040, 10000, 202)],
)
def test_registration_document_limit(monkeypatch, count, limit, expected_status):
    client, core = setup_services(monkeypatch, count, limit)
    response = client.post(
        f"/api/v1/tests/{TEST_ID}/corpora/{CORPUS_ID}/embedding-runs",
        json={"configuration": {}},
    )
    assert response.status_code == expected_status
    if expected_status == 422:
        assert response.json()["code"] == "DOCUMENT_LIMIT_EXCEEDED"
        assert response.json()["details"] == {"document_count": count, "max_documents": limit}
        assert f"{count} documents" in response.json()["message"]
        assert f"limit of {limit} documents" in response.json()["message"]
        assert "server configuration restriction" in response.json()["message"]
        core.create_job.assert_not_called()
    else:
        core.register_embedding_run.assert_called_once()


@pytest.mark.parametrize(("count", "disabled"), [(9, False), (10, False), (11, True)])
def test_dashboard_document_limit_message_and_action(monkeypatch, count, disabled):
    client, _ = setup_services(monkeypatch, count, 10)
    response = client.get("/", params={"test_id": TEST_ID})
    assert response.status_code == 200
    assert "Server document limit: 10 per collection" in response.text
    assert ('type="submit" disabled>Create vector index' in response.text) == disabled
    assert "Convert the documents in this collection into vectors for semantic search." in response.text
    if disabled:
        assert "This collection contains 11 documents" in response.text
        assert "limit of 10 documents" in response.text
        assert "server configuration restriction" in response.text


def test_dashboard_selects_dataset_automatically_without_inspect(monkeypatch):
    client, _ = setup_services(monkeypatch, 9, 10)
    response = client.get("/")
    assert response.status_code == 200
    assert 'onchange="this.form.submit()"' in response.text
    assert ">Inspect<" not in response.text


def test_dataset_selection_load_is_read_only(monkeypatch):
    client, core = setup_services(monkeypatch, 9, 10)
    response = client.get("/", params={"test_id": TEST_ID})
    assert response.status_code == 200
    assert f'value="{TEST_ID}" selected' in response.text
    core.create_job.assert_not_called()
    core.register_embedding_run.assert_not_called()


def test_worker_tokenization_keeps_document_limit():
    config = EmbeddingConfiguration(max_documents=2)
    docs = [
        {"document_id": str(i), "content": "text", "content_checksum": "a" * 64}
        for i in range(3)
    ]
    assert len(tokenize_documents(docs[:2], config)) == 2
    with pytest.raises(InputLimitError, match="Corpus has 3 documents"):
        tokenize_documents(docs, config)
