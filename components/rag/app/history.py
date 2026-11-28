import json
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from vector_store.repository import authorized_test_schema, engine


logger = logging.getLogger(__name__)
MAX_HISTORY_ITEMS = 100


def save_answer(test_id: str, result: dict[str, Any]) -> None:
    schema = authorized_test_schema(test_id)
    answer_id = str(UUID(result["request_id"]))
    try:
        with engine.begin() as connection:
            connection.execute(text(f'''
                INSERT INTO "{schema}".rag_answer_history
                    (answer_id, query, outcome, answer_payload, created_at)
                VALUES (:answer_id, :query, :outcome, CAST(:payload AS jsonb), :created_at)
            '''), {
                "answer_id": answer_id,
                "query": result["query"],
                "outcome": result["outcome"],
                "payload": json.dumps(result, ensure_ascii=False),
                "created_at": result["created_at"],
            })
            connection.execute(text(f'''
                DELETE FROM "{schema}".rag_answer_history
                WHERE answer_id IN (
                    SELECT answer_id FROM "{schema}".rag_answer_history
                    ORDER BY created_at DESC, answer_id
                    OFFSET :retained
                )
            '''), {"retained": MAX_HISTORY_ITEMS})
    except SQLAlchemyError as error:
        logger.error("Could not save RAG answer history; error_type=%s", type(error).__name__)
        raise RuntimeError("RAG answer history is unavailable.") from error


def list_answers(test_id: str, limit: int = 50) -> list[dict[str, Any]]:
    schema = authorized_test_schema(test_id)
    if not 1 <= limit <= MAX_HISTORY_ITEMS:
        raise ValueError(f"History limit must be between 1 and {MAX_HISTORY_ITEMS}.")
    try:
        with engine.connect() as connection:
            rows = connection.execute(text(f'''
                SELECT answer_id, query, outcome, created_at
                FROM "{schema}".rag_answer_history
                ORDER BY created_at DESC, answer_id
                LIMIT :limit
            '''), {"limit": limit}).mappings().all()
    except SQLAlchemyError as error:
        logger.error("Could not read RAG answer history; error_type=%s", type(error).__name__)
        raise RuntimeError("RAG answer history is unavailable.") from error
    return [
        {
            "answer_id": str(row["answer_id"]),
            "query": row["query"],
            "outcome": row["outcome"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]


def get_answer(test_id: str, answer_id: str) -> dict[str, Any] | None:
    schema = authorized_test_schema(test_id)
    answer_uuid = UUID(answer_id)
    try:
        with engine.connect() as connection:
            row = connection.execute(text(f'''
                SELECT answer_payload
                FROM "{schema}".rag_answer_history
                WHERE answer_id=:answer_id
            '''), {"answer_id": answer_uuid}).scalar_one_or_none()
    except SQLAlchemyError as error:
        logger.error("Could not read RAG answer detail; error_type=%s", type(error).__name__)
        raise RuntimeError("RAG answer history is unavailable.") from error
    return row
