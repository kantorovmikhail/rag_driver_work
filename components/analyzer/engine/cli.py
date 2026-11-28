import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .configuration import load_analysis_config
from .export import (
    export_analysis_result,
    export_geographic_temporal_enrichment,
    export_semantic_enrichment,
)
from .geography import (
    EmptySettlementIndex,
    OSMAdministrativeBoundaryIndex,
    OSMSettlementIndex,
    OSMWayTagLookup,
    ValhallaTraceAttributesProvider,
    enrich_geography,
    sha256_file,
)
from .models import AnalysisContext, GPSObservation, RawObservation
from .pipeline import AnalysisEngine
from .semantic import enrich_analysis_result, resolve_chunking_strategy
from .temporal import build_temporal_summaries


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="gps-analyze",
        description="Analyze raw GPS observations independently of Generator.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    analyze_parser = subparsers.add_parser("analyze", help="Analyze a CSV or JSONL input file")
    analyze_parser.add_argument("--input", required=True, help="Four-field GPS CSV or JSONL")
    analyze_parser.add_argument("--config", required=True, help="JSON or YAML analysis config")
    analyze_parser.add_argument("--output-dir", required=True, help="New output directory")
    analyze_parser.add_argument("--test-environment-id")
    analyze_parser.add_argument("--dataset-revision", type=int)
    analyze_parser.add_argument(
        "--driver-directory",
        help="Core driver-directory JSON snapshot for optional semantic enrichment",
    )
    analyze_parser.add_argument(
        "--geographic",
        action="store_true",
        help="Match reliable GPS sequences against local Valhalla and OSM references",
    )
    analyze_parser.add_argument(
        "--valhalla-url",
        default=os.getenv("VALHALLA_URL", "http://127.0.0.1:8002"),
    )
    analyze_parser.add_argument(
        "--osm-pbf",
        default="components/generator/data/osm/kazakhstan.osm.pbf",
    )
    analyze_parser.add_argument(
        "--osm-way-index",
        default="components/generator/data/osm/kazakhstan-way-tags.sqlite",
    )
    analyze_parser.add_argument(
        "--geographic-cache-dir",
        default="data/scenarios/analysis_enriched/geographic-cache",
    )
    analyze_parser.add_argument(
        "--long-stop-threshold-minutes",
        type=int,
        default=120,
    )
    analyze_parser.add_argument(
        "--include-intervals",
        action="store_true",
        help="Also write interval diagnostics to intervals.jsonl",
    )
    analyze_parser.add_argument(
        "--force",
        action="store_true",
        help="Allow replacing files in an existing output directory",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    if output_dir.exists() and any(output_dir.iterdir()) and not args.force:
        parser.error(f"output directory is not empty: {output_dir}; use --force to overwrite")
    if args.long_stop_threshold_minutes <= 0:
        parser.error("--long-stop-threshold-minutes must be positive")
    try:
        processing_started = time.perf_counter()
        config = load_analysis_config(args.config)
        input_path = Path(args.input)
        records = list(_read_observations(input_path))
        context = AnalysisContext(
            test_environment_id=args.test_environment_id,
            dataset_revision=args.dataset_revision,
        )
        result = AnalysisEngine(config).analyze(
            records,
            context,
            include_intervals=args.include_intervals or args.geographic,
        )
        files = export_analysis_result(
            result,
            output_dir,
            include_intervals=args.include_intervals,
        )
        enrichment = None
        geography = None
        temporal = None
        if args.geographic:
            observations = [
                GPSObservation.model_validate(record)
                for record in records
            ]
            pbf_path = Path(args.osm_pbf)
            pbf_checksum = sha256_file(pbf_path)
            cache_dir = Path(args.geographic_cache_dir)
            provider = ValhallaTraceAttributesProvider(
                args.valhalla_url,
                map_checksum=pbf_checksum,
                cache_directory=cache_dir / "trace-attributes",
            )
            settlement_error = None
            try:
                settlements = OSMSettlementIndex(
                    pbf_path,
                    cache_dir / "settlements-v1.sqlite",
                    pbf_checksum=pbf_checksum,
                )
            except (OSError, RuntimeError, ValueError) as error:
                settlements = EmptySettlementIndex()
                settlement_error = str(error)
            administrative_boundaries = None
            administrative_boundary_error = None
            if settlement_error is None:
                try:
                    administrative_boundaries = OSMAdministrativeBoundaryIndex(
                        pbf_path,
                        cache_dir / "administrative-boundaries-v1.sqlite",
                        settlements,
                        pbf_checksum=pbf_checksum,
                    )
                except (OSError, RuntimeError, ValueError) as error:
                    administrative_boundary_error = str(error)
            geography = enrich_geography(
                result,
                observations,
                provider,
                OSMWayTagLookup(args.osm_way_index),
                settlements,
                osm_pbf_checksum=pbf_checksum,
                administrative_boundaries=administrative_boundaries,
                pbf_path=pbf_path,
                way_tag_cache_path=cache_dir / f"way-tags-{pbf_checksum[:16]}.sqlite",
                settlement_error=settlement_error,
                administrative_boundary_error=administrative_boundary_error,
            )
            temporal = build_temporal_summaries(
                result,
                timezone_name=config.timezone,
                long_stop_threshold_minutes=args.long_stop_threshold_minutes,
            )
        elif args.driver_directory:
            temporal = build_temporal_summaries(
                result,
                timezone_name=config.timezone,
                long_stop_threshold_minutes=args.long_stop_threshold_minutes,
            )

        if args.driver_directory:
            directory_payload = json.loads(
                Path(args.driver_directory).read_text(encoding="utf-8")
            )
            if not isinstance(directory_payload, dict):
                raise ValueError("Driver directory snapshot must be a JSON object.")
            enrichment = enrich_analysis_result(
                result,
                directory_payload,
                geography=geography,
                temporal=temporal,
                chunking_strategy=resolve_chunking_strategy(
                    config.chunking.strategy_id,
                    config.chunking.strategy_version,
                ),
            )
            files.update(export_semantic_enrichment(enrichment, output_dir))
        files.update(export_geographic_temporal_enrichment(
            geography,
            temporal,
            output_dir,
        ))
        processing_duration = time.perf_counter() - processing_started
    except (
        OSError,
        ValueError,
        RuntimeError,
        ValidationError,
        json.JSONDecodeError,
    ) as error:
        print(f"gps-analyze: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    print(json.dumps({
        "semantic_result_checksum": result.manifest.semantic_result_checksum,
        "analysis_config_hash": result.manifest.analysis_config_hash,
        "event_count": len(result.events),
        "driver_count": len(result.driver_statistics),
        "semantic_corpus_checksum": (
            enrichment.metadata.semantic_corpus_checksum if enrichment else None
        ),
        "driver_identity_snapshot_checksum": (
            enrichment.metadata.driver_identity_snapshot_checksum if enrichment else None
        ),
        "document_counts_by_type": (
            enrichment.metadata.document_counts_by_type if enrichment else None
        ),
        "estimated_document_tokens": (
            enrichment.metadata.estimated_token_count if enrichment else None
        ),
        "geographic_metrics": (
            {
                "provider_id": geography.provider_id,
                "provider_version": geography.provider_version,
                "eligible_interval_count": geography.eligible_interval_count,
                "matched_interval_count": geography.matched_interval_count,
                "match_coverage": geography.match_coverage,
                "explicit_speed_limit_interval_count": (
                    geography.explicit_speed_limit_interval_count
                ),
                "explicit_speed_limit_coverage": (
                    geography.explicit_speed_limit_coverage
                ),
                "place_observation_count": geography.place_observation_count,
                "administrative_boundary_observation_count": (
                    geography.administrative_boundary_observation_count
                ),
                "place_name_coverage": geography.place_name_coverage,
                "possible_speeding_event_count": sum(
                    event.event_type == "POSSIBLE_SPEEDING"
                    for event in geography.events
                ),
                "place_event_count": sum(
                    event.event_type == "CITY_PROXIMITY"
                    for event in geography.events
                ),
                "trace_request_count": geography.trace_request_count,
                "trace_cache_hit_count": geography.trace_cache_hit_count,
                "provider_errors": [
                    item.model_dump(mode="json")
                    for item in geography.provider_errors
                ],
            }
            if geography else None
        ),
        "temporal_metrics": (
            {
                "inferred_trip_count": len(temporal.inferred_trips),
                "daily_summary_count": len(temporal.daily_summaries),
                "driver_period_summary_count": len(temporal.driver_period_summaries),
                "long_stop_threshold_minutes": temporal.long_stop_threshold_minutes,
                "timezone": temporal.timezone_name,
            }
            if temporal else None
        ),
        "processing_duration_seconds": processing_duration,
        "data_quality_error_count": sum(
            issue.severity == "ERROR" for issue in result.data_quality_issues
        ),
        "output_files": {name: str(path) for name, path in files.items()},
    }, indent=2, sort_keys=True))
    if any(issue.severity == "ERROR" for issue in result.data_quality_issues):
        raise SystemExit(1)


def _read_observations(path: Path) -> list[RawObservation]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            expected = {"driver_id", "recorded_at", "latitude", "longitude"}
            actual = set(reader.fieldnames or ())
            if not expected.issubset(actual):
                raise ValueError(f"CSV requires fields: {', '.join(sorted(expected))}")
            return [dict(row) for row in reader]
    if suffix in {".jsonl", ".ndjson"}:
        records: list[RawObservation] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                value: Any = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError(f"JSONL line {line_number} must contain an object")
                records.append(value)
        return records
    raise ValueError("Input file extension must be .csv, .jsonl, or .ndjson")
