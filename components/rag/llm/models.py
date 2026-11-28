from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LLMGenerationResult:
    text: str
    provider_id: str
    requested_model_id: str
    actual_model_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    request_count: int
    retry_count: int
    request_id: str | None


class LLMProviderError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        http_status: int | None = None,
    ) -> None:
        self.code = code
        self.safe_message = message
        self.retryable = retryable
        self.http_status = http_status
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.safe_message,
            "retryable": self.retryable,
            "http_status": self.http_status,
        }
