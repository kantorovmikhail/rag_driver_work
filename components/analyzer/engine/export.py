import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from uuid import UUID

from .models import AnalysisResult
from .geography import GeographicEnrichmentResult
from .semantic import SemanticEnrichmentResult
from .temporal import TemporalSummaryResult


def export_analysis_result(
    result: AnalysisResult,
    output_dir: str | Path,
    *,
    include_intervals: bool = False,
) -> dict[str, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "events": directory / "events.jsonl",
        "driver_statistics": directory / "driver-statistics.json",
        "dataset_statistics": directory / "dataset-statistics.json",
        "manifest": directory / "analysis-manifest.json",
        "data_quality_report": directory / "data-quality-report.json",
    }
    with paths["events"].open("w", encoding="utf-8") as handle:
        for event in result.events:
            handle.write(_json_line(event.model_dump(mode="json")))
            handle.write("\n")
    _write_json(paths["driver_statistics"], [
        item.model_dump(mode="json") for item in result.driver_statistics
    ])
    _write_json(paths["dataset_statistics"], result.dataset_statistics.model_dump(mode="json"))
    _write_json(paths["manifest"], result.manifest.model_dump(mode="json"))
    _write_json(paths["data_quality_report"], {
        "issue_count": len(result.data_quality_issues),
        "error_count": sum(issue.severity == "ERROR" for issue in result.data_quality_issues),
        "warning_count": sum(issue.severity == "WARNING" for issue in result.data_quality_issues),
        "issues": [issue.model_dump(mode="json") for issue in result.data_quality_issues],
    })
    if include_intervals:
        paths["intervals"] = directory / "intervals.jsonl"
        with paths["intervals"].open("w", encoding="utf-8") as handle:
            for interval in result.intervals:
                handle.write(_json_line(interval.model_dump(mode="json")))
                handle.write("\n")
    else:
        stale_intervals = directory / "intervals.jsonl"
        if stale_intervals.exists():
            stale_intervals.unlink()
    for stale_name in (
        "semantic-documents.jsonl",
        "enrichment-metadata.json",
        "corpus-manifest.json",
    ):
        stale_path = directory / stale_name
        if stale_path.exists():
            stale_path.unlink()
    return paths


def export_semantic_enrichment(
    result: SemanticEnrichmentResult,
    output_dir: str | Path,
) -> dict[str, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "semantic_documents": directory / "semantic-documents.jsonl",
        "enrichment_metadata": directory / "enrichment-metadata.json",
        "corpus_manifest": directory / "corpus-manifest.json",
    }
    with paths["semantic_documents"].open("w", encoding="utf-8") as handle:
        for document in result.documents:
            handle.write(_json_line(document.model_dump(mode="json")))
            handle.write("\n")
    _write_json(paths["enrichment_metadata"], result.metadata.model_dump(mode="json"))
    _write_json(paths["corpus_manifest"], result.corpus_manifest.model_dump(mode="json"))
    return paths


def export_geographic_temporal_enrichment(
    geography: GeographicEnrichmentResult | None,
    temporal: TemporalSummaryResult | None,
    output_dir: str | Path,
) -> dict[str, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    if geography is not None:
        paths["geographic_enrichment"] = directory / "geographic-enrichment.json"
        _write_json(paths["geographic_enrichment"], geography.model_dump(mode="json"))
    if temporal is not None:
        paths["temporal_summaries"] = directory / "temporal-summaries.json"
        _write_json(paths["temporal_summaries"], _json_compatible(asdict(temporal)))
    return paths


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _json_line(payload: object) -> str:
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def _json_compatible(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if is_dataclass(value):
        return _json_compatible(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_compatible(item) for item in value]
    return value
