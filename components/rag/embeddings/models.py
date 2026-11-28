from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EmbeddingResult:
    vector: tuple[float, ...]
    provider_id: str
    model_id: str
    dimensions: int
    provider_tokens: int | None
    request_metadata: dict[str, Any]


@dataclass(frozen=True)
class EmbeddingBatchResult:
    results: tuple[EmbeddingResult, ...]
    provider_id: str
    model_id: str
    dimensions: int
    provider_tokens: int | None
    request_count: int
    retry_count: int
    request_metadata: dict[str, Any]


class EmbeddingProviderError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        retry_after_seconds: float | None = None,
        http_status: int | None = None,
    ) -> None:
        self.code = code
        self.safe_message = message
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds
        self.http_status = http_status
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.safe_message,
            "retryable": self.retryable,
            "http_status": self.http_status,
        }
