import hashlib
import json
import math
import struct
from collections.abc import Sequence


def canonical_checksum(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def vector_checksum(vector: Sequence[float]) -> str:
    return canonical_checksum([float(value) for value in vector])


def normalize_for_pgvector(vector: Sequence[float]) -> tuple[float, ...]:
    try:
        values = tuple(
            struct.unpack("!f", struct.pack("!f", float(value)))[0]
            for value in vector
        )
    except (OverflowError, struct.error) as error:
        raise ValueError("Vector cannot be represented safely by pgvector.") from error
    if not values or not all(math.isfinite(value) for value in values):
        raise ValueError("Vector cannot be represented safely by pgvector.")
    if not any(value != 0 for value in values):
        raise ValueError("Vector underflows to zero in pgvector storage.")
    return values


def cache_key(
    *,
    provider_id: str,
    model_id: str,
    dimensions: int,
    input_checksum: str,
    configuration_checksum: str,
    input_policy: str,
    input_version: str,
) -> str:
    return canonical_checksum({
        "provider_id": provider_id,
        "model_id": model_id,
        "model_version": None,
        "dimensions": dimensions,
        "input_checksum": input_checksum,
        "configuration_checksum": configuration_checksum,
        "input_construction_policy": input_policy,
        "input_construction_version": input_version,
    })
