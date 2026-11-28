from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from config import Settings, settings


SUPPORTED_EMBEDDING_MODELS = {
    "text-embedding-3-small": {"dimensions": 1536, "custom_dimensions": True},
    "text-embedding-3-large": {"dimensions": 3072, "custom_dimensions": True},
    "text-embedding-ada-002": {"dimensions": 1536, "custom_dimensions": False},
}


class EmbeddingConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str = "openai"
    model_id: str = "text-embedding-3-small"
    requested_dimensions: int = Field(default=1536, ge=1, le=16000)
    batch_size: int = Field(default=64, ge=1, le=2048)
    max_batch_tokens: int = Field(default=24000, ge=1, le=300000)
    max_document_tokens: int = Field(default=8191, ge=1, le=8192)
    request_timeout_seconds: int = Field(default=30, ge=1, le=300)
    retry_count: int = Field(default=2, ge=0, le=5)
    max_documents: int = Field(default=10000, ge=1, le=10000)
    distance_metric: str = "cosine"
    input_construction_policy: str = "content-only"
    input_construction_version: str = "1.0.0"
    api_base_url: str = "https://api.openai.com/v1"

    @model_validator(mode="after")
    def validate_supported_model(self) -> "EmbeddingConfiguration":
        if self.provider_id != "openai":
            raise ValueError("Only the configured OpenAI embedding provider is currently supported.")
        if self.model_id not in SUPPORTED_EMBEDDING_MODELS:
            raise ValueError("The configured model is not in the capability-verified embedding model list.")
        model = SUPPORTED_EMBEDDING_MODELS[self.model_id]
        if self.requested_dimensions > model["dimensions"]:
            raise ValueError("Requested dimensions exceed the selected model's supported dimensions.")
        if not model["custom_dimensions"] and self.requested_dimensions != model["dimensions"]:
            raise ValueError("The selected model requires its fixed output dimensions.")
        if self.distance_metric != "cosine":
            raise ValueError("Only cosine distance is supported by this ingestion baseline.")
        if self.input_construction_policy != "content-only":
            raise ValueError("Only the versioned content-only input policy is supported.")
        parsed = urlsplit(self.api_base_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("The API base URL must be an HTTP(S) URL without credentials or query values.")
        return self

    @classmethod
    def from_settings(cls, configured: Settings = settings) -> "EmbeddingConfiguration":
        return cls(
            model_id=configured.openai_embedding_model,
            requested_dimensions=configured.openai_embedding_dimensions,
            batch_size=configured.embedding_batch_size,
            max_batch_tokens=configured.embedding_max_batch_tokens,
            max_document_tokens=configured.embedding_max_document_tokens,
            request_timeout_seconds=configured.embedding_request_timeout_seconds,
            retry_count=configured.embedding_retry_count,
            max_documents=configured.embedding_max_documents,
            api_base_url=configured.openai_base_url.rstrip("/"),
        )
