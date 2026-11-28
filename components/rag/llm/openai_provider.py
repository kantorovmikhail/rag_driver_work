import random
import time
from collections.abc import Sequence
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
from embeddings.configuration import SUPPORTED_EMBEDDING_MODELS

from .configuration import LLMConfiguration, SUPPORTED_GENERATION_MODELS
from .models import LLMGenerationResult, LLMProviderError


class OpenAILLMProvider:
    provider_id = "openai"

    def __init__(
        self,
        configured: Settings = settings,
        *,
        client: Any | None = None,
        sleep=time.sleep,
        random_value=random.random,
    ) -> None:
        self._settings = configured
        self._sleep = sleep
        self._random_value = random_value
        if client is not None:
            self._client = client
        else:
            api_key = configured.openai_api_key
            if api_key is None or not api_key.get_secret_value().strip():
                raise LLMProviderError(
                    "CREDENTIALS_NOT_CONFIGURED",
                    "OpenAI API credentials are not configured on the server.",
                )
            self._client = OpenAI(
                api_key=api_key.get_secret_value(),
                base_url=configured.openai_base_url.rstrip("/"),
                timeout=configured.llm_request_timeout_seconds,
                max_retries=0,
            )

    def generate(
        self,
        messages: Sequence[dict[str, str]],
        configuration: LLMConfiguration,
    ) -> LLMGenerationResult:
        if not messages or any(
            not isinstance(item.get("role"), str)
            or not isinstance(item.get("content"), str)
            for item in messages
        ):
            raise LLMProviderError("INVALID_MESSAGES", "Generation messages are invalid.")
        if configuration.provider_id != self.provider_id:
            raise LLMProviderError("UNSUPPORTED_PROVIDER", "The selected provider is unsupported.")
        if configuration.model_id not in SUPPORTED_GENERATION_MODELS:
            raise LLMProviderError("UNSUPPORTED_MODEL", "The selected generation model is unsupported.")

        model = configuration.model_id
        capabilities = SUPPORTED_GENERATION_MODELS[model]
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "max_completion_tokens": configuration.max_output_tokens,
        }
        if configuration.temperature is not None and capabilities["supports_temperature"]:
            kwargs["temperature"] = configuration.temperature
        if capabilities["supports_json_object"]:
            kwargs["response_format"] = {"type": "json_object"}

        retries = 0
        while True:
            try:
                response = self._client.chat.completions.create(**kwargs)
                break
            except Exception as error:
                mapped = self._map_error(error)
                if not mapped.retryable or retries >= configuration.retry_count:
                    raise mapped from error
                self._sleep(min(4.0, 0.4 * (2**retries)) + self._random_value() * 0.2)
                retries += 1

        choices = getattr(response, "choices", None)
        if not isinstance(choices, (list, tuple)) or not choices:
            raise LLMProviderError("MALFORMED_RESPONSE", "OpenAI returned no generation choices.")
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise LLMProviderError("EMPTY_RESPONSE", "OpenAI returned an empty answer.")

        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", None) if usage else None
        output_tokens = getattr(usage, "completion_tokens", None) if usage else None
        if not self._valid_usage(input_tokens) or not self._valid_usage(output_tokens):
            raise LLMProviderError("MALFORMED_RESPONSE", "OpenAI returned invalid token usage.")
        actual_model = getattr(response, "model", None)
        request_id = getattr(response, "_request_id", None)
        return LLMGenerationResult(
            text=content,
            provider_id=self.provider_id,
            requested_model_id=model,
            actual_model_id=actual_model if isinstance(actual_model, str) else None,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            request_count=1 + retries,
            retry_count=retries,
            request_id=request_id if isinstance(request_id, str) else None,
        )

    def discover_models(self) -> dict[str, Any]:
        try:
            response = self._client.models.list()
        except Exception as error:
            mapped = self._map_error(error)
            return {"status": "unavailable", "models": [], "error": mapped.as_dict()}

        models = []
        for item in getattr(response, "data", []):
            model_id = getattr(item, "id", None)
            if not isinstance(model_id, str):
                continue
            if model_id in SUPPORTED_GENERATION_MODELS:
                capability = "text_generation"
                supported = True
                source = SUPPORTED_GENERATION_MODELS[model_id]["capability_source"]
            elif model_id in SUPPORTED_EMBEDDING_MODELS:
                capability = "embedding"
                supported = False
                source = "verified_embedding_model_registry"
            else:
                capability = "unknown"
                supported = False
                source = "provider_model_list_does_not_verify_capability"
            models.append({
                "model_id": model_id,
                "capability": capability,
                "supported_for_generation": supported,
                "capability_source": source,
            })
        models.sort(key=lambda item: item["model_id"])
        return {"status": "available", "models": models}

    @staticmethod
    def _valid_usage(value: Any) -> bool:
        return value is None or (
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
        )

    @staticmethod
    def _map_error(error: Exception) -> LLMProviderError:
        status = getattr(error, "status_code", None)
        if isinstance(error, AuthenticationError) or status == 401:
            return LLMProviderError("INVALID_CREDENTIALS", "OpenAI rejected the configured API credentials.", http_status=401)
        if isinstance(error, PermissionDeniedError) or status == 403:
            return LLMProviderError("PERMISSION_DENIED", "The OpenAI account cannot use the selected model.", http_status=403)
        if isinstance(error, NotFoundError) or status == 404:
            return LLMProviderError("UNSUPPORTED_MODEL", "The selected OpenAI model was not found.", http_status=404)
        if isinstance(error, RateLimitError) or status == 429:
            if getattr(error, "code", None) == "insufficient_quota":
                return LLMProviderError("INSUFFICIENT_QUOTA", "The OpenAI account has insufficient API quota.", http_status=429)
            return LLMProviderError("RATE_LIMITED", "OpenAI rate-limited the generation request.", retryable=True, http_status=429)
        if isinstance(error, BadRequestError) or status == 400:
            return LLMProviderError("INVALID_REQUEST", "OpenAI rejected the generation configuration.", http_status=400)
        if isinstance(error, (APITimeoutError, TimeoutError)):
            return LLMProviderError("REQUEST_TIMEOUT", "The OpenAI generation request timed out.", retryable=True)
        if isinstance(error, (APIConnectionError, ConnectionError)):
            return LLMProviderError("NETWORK_ERROR", "Could not connect to the OpenAI API.", retryable=True)
        if isinstance(error, (InternalServerError, APIStatusError)) or (
            isinstance(status, int) and status >= 500
        ):
            return LLMProviderError("PROVIDER_UNAVAILABLE", "OpenAI returned a transient generation error.", retryable=True, http_status=status)
        return LLMProviderError("PROVIDER_ERROR", "The OpenAI generation request failed.")
