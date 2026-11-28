from collections.abc import Sequence
from typing import Any, Protocol

from .configuration import LLMConfiguration
from .models import LLMGenerationResult


class LLMProvider(Protocol):
    provider_id: str

    def generate(
        self,
        messages: Sequence[dict[str, str]],
        configuration: LLMConfiguration,
    ) -> LLMGenerationResult:
        ...

    def discover_models(self) -> dict[str, Any]:
        ...
