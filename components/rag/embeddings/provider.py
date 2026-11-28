from collections.abc import Sequence
from typing import Protocol

from .models import EmbeddingBatchResult, EmbeddingResult


class EmbeddingProvider(Protocol):
    def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatchResult:
        ...

    def embed_query(self, query: str) -> EmbeddingResult:
        ...
