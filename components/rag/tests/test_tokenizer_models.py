import tiktoken

from app.context import _tokenizer
from embeddings.batching import count_tokens
from llm.configuration import SUPPORTED_GENERATION_MODELS


def test_supported_model_tokenization_remains_consistent():
    text = "Водитель проехал 12 км; GPS-сигнал отсутствовал 5 минут."
    assert count_tokens(text, "text-embedding-3-small") == 28
    assert {
        model: _tokenizer(model).name for model in SUPPORTED_GENERATION_MODELS
    } == {
        "gpt-4o-mini": "o200k_base",
        "gpt-4.1-mini": "cl100k_base",
    }
    assert len(tiktoken.get_encoding("o200k_base").encode(text)) == 20
