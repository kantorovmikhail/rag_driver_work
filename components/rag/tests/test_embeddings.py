from dataclasses import dataclass, field
import math
import unittest

from pydantic import ValidationError
from fastapi.testclient import TestClient
from unittest.mock import Mock, patch

from config import Settings
from embeddings.batching import InputLimitError, build_batches, tokenize_documents
from embeddings.configuration import EmbeddingConfiguration
from embeddings.input_builder import build_embedding_input
from embeddings.models import EmbeddingProviderError
from embeddings.openai_provider import OpenAIEmbeddingProvider
from app.clients import AnalyzerClient
from app.main import RagApiError, _configuration, app
from vector_store.models import cache_key, normalize_for_pgvector, vector_checksum


MODEL = "text-embedding-3-small"


@dataclass
class Item:
    index: int
    embedding: list[float]


@dataclass
class Usage:
    prompt_tokens: int = 5


@dataclass
class Response:
    model: str
    data: list[Item]
    usage: Usage | None = field(default_factory=Usage)
    _request_id: str = "req-test"


class FakeEmbeddings:
    def __init__(self, response=None, errors=()):
        self.response = response
        self.errors = list(errors)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return self.response


class FakeClient:
    def __init__(self, response=None, errors=()):
        self.embeddings = FakeEmbeddings(response, errors)
        self.models = None


def configuration(**overrides):
    values = {
        "model_id": MODEL,
        "requested_dimensions": 3,
        "batch_size": 2,
        "max_batch_tokens": 8,
        "max_document_tokens": 20,
        "max_documents": 10,
    }
    values.update(overrides)
    return EmbeddingConfiguration(**values)


class EmbeddingProviderTests(unittest.TestCase):
    def test_orders_out_of_order_provider_results_by_response_index(self):
        client = FakeClient(Response(
            model=MODEL,
            data=[
                Item(index=1, embedding=[0.0, 1.0, 0.0]),
                Item(index=0, embedding=[1.0, 0.0, 0.0]),
            ],
        ))
        provider = OpenAIEmbeddingProvider(configuration(), client=client)

        result = provider.embed_documents(["first", "second"])

        self.assertEqual(result.results[0].vector, (1.0, 0.0, 0.0))
        self.assertEqual(result.results[1].vector, (0.0, 1.0, 0.0))
        self.assertEqual(result.provider_tokens, 5)
        self.assertEqual(client.embeddings.calls[0]["input"], ["first", "second"])
        self.assertEqual(client.embeddings.calls[0]["dimensions"], 3)

    def test_rejects_missing_or_duplicate_result_indexes(self):
        for data in (
            [Item(index=0, embedding=[1.0, 0.0, 0.0])],
            [
                Item(index=0, embedding=[1.0, 0.0, 0.0]),
                Item(index=0, embedding=[0.0, 1.0, 0.0]),
            ],
        ):
            provider = OpenAIEmbeddingProvider(
                configuration(),
                client=FakeClient(Response(model=MODEL, data=data)),
            )
            with self.assertRaises(EmbeddingProviderError) as error:
                provider.embed_documents(["first", "second"])
            self.assertEqual(error.exception.code, "MALFORMED_RESPONSE")

    def test_rejects_dimension_nonfinite_zero_and_invalid_numeric_values(self):
        vectors = (
            [1.0, 0.0],
            [math.nan, 0.0, 1.0],
            [math.inf, 0.0, 1.0],
            [0.0, 0.0, 0.0],
            [True, 1.0, 0.0],
        )
        for vector in vectors:
            provider = OpenAIEmbeddingProvider(
                configuration(),
                client=FakeClient(Response(model=MODEL, data=[Item(0, vector)])),
            )
            with self.assertRaises(EmbeddingProviderError):
                provider.embed_documents(["text"])

    def test_rejects_empty_inputs_and_preserves_cyrillic(self):
        client = FakeClient(Response(model=MODEL, data=[Item(0, [1.0, 0.0, 0.0])]))
        provider = OpenAIEmbeddingProvider(configuration(), client=client)
        with self.assertRaises(EmbeddingProviderError):
            provider.embed_documents(["  "])
        provider.embed_documents(["Водитель Анастасия — остановка в Астане."])
        self.assertEqual(
            client.embeddings.calls[0]["input"],
            ["Водитель Анастасия — остановка в Астане."],
        )

    def test_rejects_mismatched_response_model(self):
        provider = OpenAIEmbeddingProvider(
            configuration(),
            client=FakeClient(Response(model="different-model", data=[Item(0, [1, 0, 0])])),
        )
        with self.assertRaises(EmbeddingProviderError) as error:
            provider.embed_documents(["text"])
        self.assertEqual(error.exception.code, "MODEL_MISMATCH")

    def test_missing_credentials_are_reported_without_reading_other_tokens(self):
        configured = Settings(openai_api_key="")
        with self.assertRaises(EmbeddingProviderError) as error:
            OpenAIEmbeddingProvider(configuration(), configured=configured)
        self.assertEqual(error.exception.code, "CREDENTIALS_NOT_CONFIGURED")

    def test_retries_only_transient_provider_errors_and_reports_retry_count(self):
        class TransientError(Exception):
            status_code = 503

        client = FakeClient(
            Response(model=MODEL, data=[Item(0, [1.0, 0.0, 0.0])]),
            errors=[TransientError(), TransientError()],
        )
        waits = []
        provider = OpenAIEmbeddingProvider(
            configuration(retry_count=2),
            client=client,
            sleep=waits.append,
            random_value=lambda: 0.0,
        )

        result = provider.embed_documents(["text"])

        self.assertEqual(result.retry_count, 2)
        self.assertEqual(result.request_count, 1)
        self.assertEqual(waits, [0.5, 1.0])

    def test_does_not_retry_invalid_credentials_or_quota_errors(self):
        class ProviderError(Exception):
            def __init__(self, status_code, code=None):
                self.status_code = status_code
                self.code = code

        for source, expected in (
            (ProviderError(401), "INVALID_CREDENTIALS"),
            (ProviderError(429, "insufficient_quota"), "INSUFFICIENT_QUOTA"),
        ):
            client = FakeClient(errors=[source])
            provider = OpenAIEmbeddingProvider(configuration(retry_count=3), client=client)
            with self.assertRaises(EmbeddingProviderError) as error:
                provider.embed_documents(["text"])
            self.assertEqual(error.exception.code, expected)
            self.assertEqual(len(client.embeddings.calls), 1)

    def test_uses_bounded_retry_after_without_exposing_provider_response_body(self):
        class RateLimit(Exception):
            status_code = 429
            response = type("Response", (), {"headers": {"retry-after": "120"}})()

        client = FakeClient(
            Response(model=MODEL, data=[Item(0, [1.0, 0.0, 0.0])]),
            errors=[RateLimit()],
        )
        waits = []
        provider = OpenAIEmbeddingProvider(
            configuration(retry_count=1),
            client=client,
            sleep=waits.append,
        )
        result = provider.embed_documents(["text"])
        self.assertEqual(result.retry_count, 1)
        self.assertEqual(waits, [60.0])

    def test_configuration_rejects_unknown_capability_and_dimension_overflow(self):
        with self.assertRaises(ValidationError):
            configuration(model_id="some-chat-model")
        with self.assertRaises(ValidationError):
            configuration(requested_dimensions=1537)
        with self.assertRaises(ValidationError):
            configuration(api_base_url="http://example.test/v1")

    def test_api_cannot_override_protected_provider_endpoint_or_limits(self):
        with self.assertRaises(RagApiError) as error:
            _configuration({"api_base_url": "https://attacker.example/v1"})
        self.assertEqual(error.exception.code, "INVALID_EMBEDDING_CONFIGURATION")


class EmbeddingInputTests(unittest.TestCase):
    def test_corpus_over_total_old_limit_is_accepted(self):
        config = configuration(max_documents=1404, max_document_tokens=8191)
        docs = [
            {
                "document_id": f"doc-{index}",
                "content": "text",
                "content_checksum": "0" * 64,
            }
            for index in range(1404)
        ]
        counts = iter([316] * 1403 + [77])
        with patch("embeddings.batching.count_tokens", side_effect=lambda *_: next(counts)):
            prepared = tokenize_documents(docs, config)

        self.assertEqual(sum(item.token_count for item in prepared), 443425)
        batches = build_batches(prepared, configuration(
            max_documents=1404,
            batch_size=64,
            max_batch_tokens=24000,
        ))
        self.assertGreater(len(batches), 1)

    def test_corpus_above_250000_tokens_is_accepted(self):
        config = configuration(max_documents=200, max_document_tokens=8191)
        docs = [
            {
                "document_id": f"doc-{index}",
                "content": "text",
                "content_checksum": "0" * 64,
            }
            for index in range(200)
        ]
        with patch("embeddings.batching.count_tokens", return_value=2000):
            prepared = tokenize_documents(docs, config)

        self.assertEqual(sum(item.token_count for item in prepared), 400000)

    def test_content_only_builder_preserves_unicode_and_hashes_exact_text(self):
        text = "Анастасия Андреев остановилась в Астане."
        embedded = build_embedding_input(text)
        self.assertEqual(embedded.text, text)
        self.assertEqual(len(embedded.checksum), 64)

    def test_oversized_document_fails_without_truncation(self):
        config = configuration(max_document_tokens=1)
        with self.assertRaises(InputLimitError):
            tokenize_documents([{
                "document_id": "doc-1",
                "content": "one two three four",
                "content_checksum": "0" * 64,
            }], config)

    def test_batching_is_stable_and_respects_count_and_token_budget(self):
        config = configuration(batch_size=2, max_batch_tokens=2)
        docs = tokenize_documents([
            {
                "document_id": f"doc-{index}",
                "content": "x",
                "content_checksum": "0" * 64,
            }
            for index in range(3)
        ], config)
        batches = build_batches(docs, config)
        self.assertEqual(
            [[item.document_id for item in batch.inputs] for batch in batches],
            [["doc-0", "doc-1"], ["doc-2"]],
        )

    def test_vector_cache_identity_separates_model_and_configuration(self):
        first = cache_key(
            provider_id="openai", model_id=MODEL, dimensions=1536,
            input_checksum="a" * 64, configuration_checksum="b" * 64,
            input_policy="content-only", input_version="1.0.0",
        )
        second = cache_key(
            provider_id="openai", model_id="text-embedding-3-large", dimensions=1536,
            input_checksum="a" * 64, configuration_checksum="b" * 64,
            input_policy="content-only", input_version="1.0.0",
        )
        self.assertNotEqual(first, second)

    def test_pgvector_float32_normalization_keeps_checksum_stable(self):
        vector = normalize_for_pgvector((0.123456789, 0.25, 0.75))
        self.assertEqual(vector_checksum(vector), vector_checksum(tuple(vector)))


class RagApiTests(unittest.TestCase):
    def test_local_configuration_validation_does_not_call_provider(self):
        response = TestClient(app).post(
            "/api/v1/embeddings/validate",
            json={"configuration": {"requested_dimensions": 3}},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["valid"])
        self.assertEqual(body["provider_connectivity"], "not_checked")
        self.assertIn("no external API request", body["provider_usage"])
        self.assertNotIn("openai_api_key", response.text)

    def test_http_request_cannot_override_provider_endpoint(self):
        response = TestClient(app).post(
            "/api/v1/embeddings/validate",
            json={"configuration": {"api_base_url": "https://attacker.example/v1"}},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "INVALID_EMBEDDING_CONFIGURATION")

    def test_ingestion_without_server_credentials_fails_before_job_creation(self):
        response = TestClient(app).post(
            "/api/v1/tests/00000000-0000-4000-8000-000000000001/"
            "corpora/00000000-0000-4000-8000-000000000002/embedding-runs",
            json={"configuration": {}},
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "CREDENTIALS_NOT_CONFIGURED")

    def test_analyzer_client_deduplicates_shared_corpora_across_runs(self):
        test_id = "00000000-0000-4000-8000-000000000001"
        corpus_id = "00000000-0000-4000-8000-000000000002"
        corpus = {"corpus_id": corpus_id, "status": "PUBLISHED"}
        runs = [
            {
                "analysis_run_id": f"run-{index}",
                "status": "COMPLETED",
                "publication_status": "PUBLISHED",
                "corpora": [{
                    "corpus": corpus,
                    "corpus_valid": True,
                    "corpus_stale_reasons": [],
                }],
            }
            for index in range(2)
        ]
        client = AnalyzerClient()

        def request(method, path, **kwargs):
            if path.endswith("/analysis-runs"):
                return {"items": runs, "page_size": 100, "total": len(runs)}
            return {
                "active": True,
                "selection": {"corpus_id": corpus_id},
            }

        client.request = Mock(side_effect=request)
        result = client.list_corpora(test_id)

        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["is_active"])


if __name__ == "__main__":
    unittest.main()
