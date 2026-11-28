from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


SUPPORTED_GENERATION_MODELS: dict[str, dict[str, Any]] = {
    "gpt-4o-mini": {
        "context_window_tokens": 128000,
        "supports_temperature": True,
        "supports_json_object": True,
        "capability_source": "configured_generation_model_registry",
    },
    "gpt-4.1-mini": {
        "context_window_tokens": 1047576,
        "supports_temperature": True,
        "supports_json_object": True,
        "capability_source": "configured_generation_model_registry",
    },
}


class LLMConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str = "openai"
    model_id: str = "gpt-4o-mini"
    max_output_tokens: int = Field(default=512, ge=64, le=2048)
    temperature: float | None = Field(default=0.1, ge=0.0, le=1.0)
    request_timeout_seconds: int = Field(default=45, ge=1, le=180)
    retry_count: int = Field(default=1, ge=0, le=2)

    @classmethod
    def from_settings(cls, configured: Any) -> "LLMConfiguration":
        return cls(
            provider_id=configured.llm_provider,
            model_id=configured.openai_llm_model,
            max_output_tokens=configured.llm_max_output_tokens,
            temperature=configured.llm_temperature,
            request_timeout_seconds=configured.llm_request_timeout_seconds,
            retry_count=configured.llm_retry_count,
        )

    @model_validator(mode="after")
    def validate_supported_capabilities(self) -> "LLMConfiguration":
        if self.provider_id != "openai":
            raise ValueError("Only the configured OpenAI text-generation provider is supported.")
        if self.model_id not in SUPPORTED_GENERATION_MODELS:
            raise ValueError("The selected model is not capability-verified for text generation.")
        if (
            self.temperature is not None
            and not SUPPORTED_GENERATION_MODELS[self.model_id]["supports_temperature"]
        ):
            raise ValueError("The selected model does not support temperature.")
        return self
