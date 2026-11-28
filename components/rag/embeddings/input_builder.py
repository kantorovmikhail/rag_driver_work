from dataclasses import dataclass
import hashlib


INPUT_POLICY = "content-only"
INPUT_POLICY_VERSION = "1.0.0"


@dataclass(frozen=True)
class EmbeddingInput:
    text: str
    checksum: str


def build_embedding_input(content: str) -> EmbeddingInput:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Semantic document content must be a non-empty string.")
    return EmbeddingInput(
        text=content,
        checksum=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )
