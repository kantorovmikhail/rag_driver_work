from collections.abc import Sequence
import math
import random
import time
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    OpenAI,
    PermissionDeniedError,
    RateLimitError,
)

from config import Settings, settings
from .configuration import EmbeddingConfiguration, SUPPORTED_EMBEDDING_MODELS
from .models import (
    EmbeddingBatchResult,
    EmbeddingProviderError,
    EmbeddingResult,
)


class OpenAIEmbeddingProvider:
    provider_id = "openai"

    def __init__(
        self,
        configuration: EmbeddingConfiguration,
        configured: Settings = settings,
        *,
        client: Any | None = None,
        sleep=time.sleep,
        random_value=random.random,
    ) -> None:
        self.configuration = configuration
        self._settings = configured
        self._sleep = sleep
        self._random_value = random_value
        if client is not None:
            self._client = client
        else:
            if not configured.credentials_configured:
                raise EmbeddingProviderError(
                    "CREDENTIALS_NOT_CONFIGURED",
                    "OpenAI API credentials are not configured on the server.",
                )
            self._client = OpenAI(
                api_key=configured.openai_api_key.get_secret_value(),
                base_url=configuration.api_base_url,
                timeout=configuration.request_timeout_seconds,
                max_retries=0,
            )

    def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatchResult:
        if not texts:
            raise EmbeddingProviderError("EMPTY_BATCH", "At least one input is required.")
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise EmbeddingProviderError("EMPTY_INPUT", "Embedding inputs must not be empty.")
        model = self.configuration.model_id
        kwargs: dict[str, Any] = {"input": list(texts), "model": model}
        if SUPPORTED_EMBEDDING_MODELS[model]["custom_dimensions"]:
            kwargs["dimensions"] = self.configuration.requested_dimensions
        attempts = 0
        while True:
            try:
                response = self._client.embeddings.create(**kwargs)
                break
            except Exception as error:
                provider_error = self._safe_provider_error(error)
                if not provider_error.retryable or attempts >= self.configuration.retry_count:
                    raise provider_error from error
                delay = provider_error.retry_after_seconds
                if delay is None:
                    delay = min(8.0, 0.5 * (2**attempts)) + self._random_value() * 0.25
                self._sleep(delay)
                attempts += 1

        response_model = getattr(response, "model", None)
        if response_model != model:
            raise EmbeddingProviderError(
                "MODEL_MISMATCH",
                "The provider response model did not match the configured model.",
            )
        data = getattr(response, "data", None)
        if not isinstance(data, (list, tuple)) or len(data) != len(texts):
            raise EmbeddingProviderError(
                "MALFORMED_RESPONSE",
                "The provider returned an unexpected number of embeddings.",
            )
        ordered: list[EmbeddingResult | None] = [None] * len(texts)
        for item in data:
            index = getattr(item, "index", None)
            vector = getattr(item, "embedding", None)
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(texts):
                raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider returned an invalid embedding index.")
            if ordered[index] is not None:
                raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider returned duplicate embedding indexes.")
            normalized = self._validate_vector(vector)
            if len(normalized) != self.configuration.requested_dimensions:
                raise EmbeddingProviderError(
                    "INVALID_DIMENSIONS",
                    "The provider returned an embedding with an unexpected dimension.",
                )
            ordered[index] = EmbeddingResult(
                vector=normalized,
                provider_id=self.provider_id,
                model_id=response_model,
                dimensions=len(normalized),
                provider_tokens=None,
                request_metadata={},
            )
        if any(result is None for result in ordered):
            raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider omitted one or more embedding indexes.")
        usage = getattr(response, "usage", None)
        provider_tokens = getattr(usage, "prompt_tokens", None) if usage else None
        if provider_tokens is not None and (
            isinstance(provider_tokens, bool)
            or not isinstance(provider_tokens, int)
            or provider_tokens < 0
        ):
            raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider returned invalid token usage.")
        request_id = getattr(response, "_request_id", None)
        metadata = {"request_id": request_id} if isinstance(request_id, str) else {}
        results = tuple(
            EmbeddingResult(
                vector=item.vector,
                provider_id=item.provider_id,
                model_id=item.model_id,
                dimensions=item.dimensions,
                provider_tokens=provider_tokens,
                request_metadata=metadata,
            )
            for item in ordered
            if item is not None
        )
        return EmbeddingBatchResult(
            results=results,
            provider_id=self.provider_id,
            model_id=response_model,
            dimensions=self.configuration.requested_dimensions,
            provider_tokens=provider_tokens,
            request_count=1,
            retry_count=attempts,
            request_metadata=metadata,
        )

    def embed_query(self, query: str) -> EmbeddingResult:
        result = self.embed_documents([query])
        return result.results[0]

    def discover_models(self) -> dict[str, Any]:
        if not self._settings.credentials_configured and self._client is None:
            return {"status": "not_configured", "models": []}
        try:
            response = self._client.models.list()
        except Exception as error:
            mapped = self._safe_provider_error(error)
            return {"status": "unavailable", "error": mapped.as_dict(), "models": []}
        ids = sorted({
            item.id for item in getattr(response, "data", [])
            if isinstance(getattr(item, "id", None), str)
        })
        models = [{
            "model_id": model_id,
            "embedding_capability": model_id in SUPPORTED_EMBEDDING_MODELS,
            "capability_source": "verified_embedding_model_registry"
            if model_id in SUPPORTED_EMBEDDING_MODELS else "unknown",
        } for model_id in ids]
        return {"status": "available", "models": models}

    @staticmethod
    def _validate_vector(vector: Any) -> tuple[float, ...]:
        if not isinstance(vector, (list, tuple)) or not vector:
            raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider returned an invalid vector.")
        values: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise EmbeddingProviderError("MALFORMED_RESPONSE", "The provider returned a non-numeric vector.")
            number = float(value)
            if not math.isfinite(number):
                raise EmbeddingProviderError("NON_FINITE_VECTOR", "The provider returned a non-finite vector.")
            values.append(number)
        if math.fsum(value * value for value in values) == 0:
            raise EmbeddingProviderError("ZERO_VECTOR", "The provider returned a zero vector.")
        return tuple(values)

    @staticmethod
    def _safe_provider_error(error: Exception) -> EmbeddingProviderError:
        status = getattr(error, "status_code", None)
        retry_after = None
        response = getattr(error, "response", None)
        headers = getattr(response, "headers", {}) if response is not None else {}
        try:
            raw_retry_after = headers.get("retry-after")
            retry_after = min(60.0, max(0.0, float(raw_retry_after))) if raw_retry_after else None
        except (TypeError, ValueError):
            retry_after = None
        if isinstance(error, AuthenticationError) or status == 401:
            return EmbeddingProviderError("INVALID_CREDENTIALS", "OpenAI rejected the configured API credentials.", http_status=401)
        if isinstance(error, PermissionDeniedError) or status == 403:
            return EmbeddingProviderError("PERMISSION_DENIED", "The OpenAI account does not have permission for this model.", http_status=403)
        if isinstance(error, NotFoundError) or status == 404:
            return EmbeddingProviderError("UNSUPPORTED_MODEL", "The configured OpenAI embedding model was not found.", http_status=404)
        if isinstance(error, RateLimitError) or status == 429:
            safe_code = getattr(error, "code", None)
            if safe_code == "insufficient_quota":
                return EmbeddingProviderError("INSUFFICIENT_QUOTA", "The OpenAI account has insufficient API quota or billing.", http_status=429)
            return EmbeddingProviderError(
                "RATE_LIMITED", "OpenAI rate-limited the embedding request.",
                retryable=True, retry_after_seconds=retry_after, http_status=429,
            )
        if isinstance(error, BadRequestError) or status == 400:
            return EmbeddingProviderError("INVALID_REQUEST", "OpenAI rejected the embedding request configuration.", http_status=400)
        if isinstance(error, (APITimeoutError, TimeoutError)):
            return EmbeddingProviderError("REQUEST_TIMEOUT", "The OpenAI embedding request timed out.", retryable=True)
        if isinstance(error, (APIConnectionError, ConnectionError)):
            return EmbeddingProviderError("NETWORK_ERROR", "Could not connect to the OpenAI API.", retryable=True)
        if isinstance(error, (InternalServerError, APIStatusError)) or isinstance(status, int) and status >= 500:
            return EmbeddingProviderError("PROVIDER_UNAVAILABLE", "The OpenAI service returned a transient error.", retryable=True, http_status=status)
        return EmbeddingProviderError("PROVIDER_ERROR", "The OpenAI embedding request failed.")
