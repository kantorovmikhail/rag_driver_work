from collections.abc import Sequence
from dataclasses import dataclass

import tiktoken

from .configuration import EmbeddingConfiguration
from .input_builder import EmbeddingInput


@dataclass(frozen=True)
class TokenizedInput:
    document_id: str
    content_checksum: str
    embedded_text: EmbeddingInput
    token_count: int


@dataclass(frozen=True)
class EmbeddingBatch:
    inputs: tuple[TokenizedInput, ...]
    token_count: int


class InputLimitError(ValueError):
    pass


def count_tokens(text: str, model_id: str) -> int:
    if model_id not in {
        "text-embedding-3-small", "text-embedding-3-large", "text-embedding-ada-002"
    }:
        raise ValueError("No verified tokenizer mapping is configured for this model.")
    encoder = tiktoken.get_encoding("cl100k_base")
    return len(encoder.encode(text, disallowed_special=()))


def tokenize_documents(
    documents: Sequence[dict],
    configuration: EmbeddingConfiguration,
) -> list[TokenizedInput]:
    if len(documents) > configuration.max_documents:
        raise InputLimitError(
            f"Corpus has {len(documents)} documents; configured maximum is "
            f"{configuration.max_documents}."
        )
    tokenized: list[TokenizedInput] = []
    total_tokens = 0
    for document in documents:
        text = document.get("content")
        if not isinstance(text, str) or not text.strip():
            raise InputLimitError(
                f"Document {document.get('document_id', '<unknown>')} has empty content."
            )
        from .input_builder import build_embedding_input

        embedded = build_embedding_input(text)
        token_count = count_tokens(embedded.text, configuration.model_id)
        if token_count > configuration.max_document_tokens:
            raise InputLimitError(
                f"Document {document['document_id']} contains {token_count} tokens; "
                f"maximum is {configuration.max_document_tokens}. No content was truncated."
            )
        total_tokens += token_count
        tokenized.append(TokenizedInput(
            document_id=str(document["document_id"]),
            content_checksum=str(document["content_checksum"]),
            embedded_text=embedded,
            token_count=token_count,
        ))
    return tokenized


def build_batches(
    documents: Sequence[TokenizedInput],
    configuration: EmbeddingConfiguration,
) -> list[EmbeddingBatch]:
    batches: list[EmbeddingBatch] = []
    current: list[TokenizedInput] = []
    current_tokens = 0
    for document in documents:
        if document.token_count > configuration.max_batch_tokens:
            raise InputLimitError(
                f"Document {document.document_id} exceeds the configured batch token budget."
            )
        if current and (
            len(current) >= configuration.batch_size
            or current_tokens + document.token_count > configuration.max_batch_tokens
        ):
            batches.append(EmbeddingBatch(tuple(current), current_tokens))
            current, current_tokens = [], 0
        current.append(document)
        current_tokens += document.token_count
    if current:
        batches.append(EmbeddingBatch(tuple(current), current_tokens))
    return batches
