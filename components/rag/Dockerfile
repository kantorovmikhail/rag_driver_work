FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/components/rag \
    TIKTOKEN_CACHE_DIR=/usr/local/share/tiktoken-cache

WORKDIR /app/components/rag

COPY components/rag/pyproject.toml /app/components/rag/pyproject.toml
COPY components/rag/config.py /app/components/rag/config.py
COPY components/rag/app /app/components/rag/app
COPY components/rag/embeddings /app/components/rag/embeddings
COPY components/rag/llm /app/components/rag/llm
COPY components/rag/retrieval /app/components/rag/retrieval
COPY components/rag/vector_store /app/components/rag/vector_store
COPY components/ui/design-system.css /app/components/rag/app/static/design-system.css
COPY components/ui/htmx.min.js /app/components/rag/app/static/htmx.min.js
COPY components/ui/htmx.LICENSE /app/components/rag/app/static/htmx.LICENSE

RUN pip install --no-cache-dir --upgrade pip==24.3.1 && \
    pip install --no-cache-dir -e . && \
    mkdir -p "$TIKTOKEN_CACHE_DIR" && \
    python -c "import tiktoken; [tiktoken.get_encoding(name) for name in ('cl100k_base', 'o200k_base')]" && \
    chmod 755 "$TIKTOKEN_CACHE_DIR" && chmod 644 "$TIKTOKEN_CACHE_DIR"/*

RUN --network=none python -c "import tiktoken; [tiktoken.get_encoding(name) for name in ('cl100k_base', 'o200k_base')]"

EXPOSE 8083

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8083"]
