import hashlib
import json
import math
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

from .configuration import AnalysisConfig
from .detectors.gaps import GapFinding, MedianMultiplierGapDetector
from .detectors.movement import ThresholdMovementDetector
from .detectors.outliers import ReturnPatternFinding, ReturnPatternOutlierDetector
from .detectors.stops import AnchorRadiusStopDetector
from .models import (
    ActivityClassification,
    AnalysisContext,
    AnalysisManifest,
    AnalysisResult,
    AnalyzedEvent,
    DataQualityIssue,
    DatasetStatistics,
    DriverStatistics,
    EvidenceQuality,
    EvidenceReference,
    GPSObservation,
    GapAttributes,
    MovementAttributes,
    ObservationInterval,
    ObservationReference,
    OutlierAttributes,
    RawObservation,
    SamplingEstimate,
    StopAttributes,
)
from .sampling import MedianSamplingIntervalEstimator, SamplingIntervalEstimator
from .trajectory import build_intervals
from .version import (
    ANALYZER_VERSION,
    CONFIGURATION_SCHEMA_VERSION,
    DETECTOR_VERSIONS,
    EVENT_SCHEMA_VERSION,
    GAP_DETECTOR_ID,
    GAP_DETECTOR_VERSION,
    MOVEMENT_DETECTOR_ID,
    MOVEMENT_DETECTOR_VERSION,
    OUTLIER_DETECTOR_ID,
    OUTLIER_DETECTOR_VERSION,
    STOP_DETECTOR_ID,
    STOP_DETECTOR_VERSION,
)
from .detectors.base import GapDetector, MovementDetector, OutlierDetector, StopDetector
from .detectors.base import MovementCandidate, StopCandidate


class AnalysisEngine:
    def __init__(
        self,
        config: AnalysisConfig,
        *,
        sampling_estimator: SamplingIntervalEstimator | None = None,
        gap_detector: GapDetector | None = None,
        outlier_detector: OutlierDetector | None = None,
        stop_detector: StopDetector | None = None,
        movement_detector: MovementDetector | None = None,
    ) -> None:
        self.config = config
        self.sampling_estimator = sampling_estimator or MedianSamplingIntervalEstimator()
        self.gap_detector = gap_detector or MedianMultiplierGapDetector()
        self.outlier_detector = outlier_detector or ReturnPatternOutlierDetector()
        self.stop_detector = stop_detector or AnchorRadiusStopDetector()
        self.movement_detector = movement_detector or ThresholdMovementDetector()

    def analyze(
        self,
        observations: Iterable[RawObservation],
        context: AnalysisContext | dict[str, object] | None = None,
        *,
        include_intervals: bool = False,
    ) -> AnalysisResult:
        started = datetime.now(timezone.utc)
        timer = time.perf_counter()
        raw_records = list(observations)
        analysis_context = (
            context if isinstance(context, AnalysisContext)
            else AnalysisContext.model_validate(context or {})
        )
        issues: list[DataQualityIssue] = []
        grouped: dict[UUID, list[tuple[int, GPSObservation]]] = defaultdict(list)
        raw_counts: Counter[UUID] = Counter()
        invalid_counts: Counter[UUID] = Counter()
        canonical_input = [_canonical_raw_record(record) for record in raw_records]

        for input_index, record in enumerate(raw_records):
            possible_driver = _extract_driver_id(record)
            if possible_driver is not None:
                raw_counts[possible_driver] += 1
            try:
                observation = (
                    record if isinstance(record, GPSObservation)
                    else GPSObservation.model_validate(record)
                )
            except ValidationError as error:
                if possible_driver is not None:
                    invalid_counts[possible_driver] += 1
                issues.append(DataQualityIssue(
                    code="INVALID_OBSERVATION",
                    message=_validation_message(error),
                    severity="ERROR",
                    input_record_index=input_index,
                    driver_id=possible_driver,
                ))
                continue
            grouped[observation.driver_id].append((input_index, observation))

        per_driver_events: list[AnalyzedEvent] = []
        driver_statistics: list[DriverStatistics] = []
        all_intervals: list[ObservationInterval] = []
        interval_counts: Counter[str] = Counter()
        insufficient_count = 0

        for driver_id in sorted(set(raw_counts) | set(grouped), key=str):
            source_rows = grouped.get(driver_id, [])
            unique_rows, duplicate_count, duplicate_issues = _remove_duplicate_timestamps(
                driver_id, source_rows
            )
            invalid_counts[driver_id] += duplicate_count
            issues.extend(duplicate_issues)
            if _is_unordered(source_rows):
                issues.append(DataQualityIssue(
                    code="OBSERVATIONS_REORDERED",
                    message="Input observations were sorted by recorded_at before analysis.",
                    severity="WARNING",
                    driver_id=driver_id,
                ))
            indexed = sorted(unique_rows, key=lambda item: (item[1].recorded_at, item[0]))
            driver_events, stats, intervals, driver_issues = self._analyze_driver(
                driver_id,
                indexed,
                raw_counts[driver_id],
                invalid_counts[driver_id],
            )
            per_driver_events.extend(driver_events)
            driver_statistics.append(stats)
            all_intervals.extend(intervals)
            issues.extend(driver_issues)
            interval_counts["usable"] += stats.usable_interval_count
            interval_counts["unusable"] += stats.unusable_interval_count
            if stats.sampling_estimate.status == "INSUFFICIENT_DATA":
                insufficient_count += 1

        per_driver_events.sort(
            key=lambda event: (
                str(event.driver_id),
                event.started_at,
                event.ended_at,
                event.event_type,
                str(event.event_id),
            )
        )
        driver_statistics.sort(key=lambda stat: str(stat.driver_id))
        issues.sort(key=lambda issue: (
            str(issue.driver_id or ""),
            issue.input_record_index if issue.input_record_index is not None else -1,
            issue.code,
        ))
        events_by_type = Counter(event.event_type for event in per_driver_events)
        dataset_statistics = DatasetStatistics(
            input_driver_count=len(set(raw_counts) | set(grouped)),
            successfully_analyzed_driver_count=sum(
                stat.accepted_observation_count > 0 for stat in driver_statistics
            ),
            insufficient_data_driver_count=insufficient_count,
            total_raw_observations=len(raw_records),
            detected_events_by_type={
                event_type: events_by_type[event_type]
                for event_type in ("MOVEMENT", "STOP", "OBSERVATION_GAP", "GPS_OUTLIER")
            },
            total_usable_intervals=interval_counts["usable"],
            total_unusable_intervals=interval_counts["unusable"],
            aggregated_observed_movement_distance_meters=sum(
                stat.estimated_observed_movement_distance_meters for stat in driver_statistics
            ),
            data_quality_warning_count=sum(issue.severity == "WARNING" for issue in issues),
        )

        effective_config = self.config.model_dump(mode="json")
        config_hash = _stable_hash(effective_config)
        input_checksum = _stable_hash(sorted(canonical_input))
        semantic_payload = {
            "analyzer_version": ANALYZER_VERSION,
            "configuration_schema_version": CONFIGURATION_SCHEMA_VERSION,
            "event_schema_version": EVENT_SCHEMA_VERSION,
            "effective_analysis_configuration": effective_config,
            "detector_versions": DETECTOR_VERSIONS,
            "test_environment_id": str(analysis_context.test_environment_id)
            if analysis_context.test_environment_id else None,
            "dataset_revision": analysis_context.dataset_revision,
            "input_observations_checksum": input_checksum,
            "events": [event.model_dump(mode="json") for event in per_driver_events],
            "driver_statistics": [stat.model_dump(mode="json") for stat in driver_statistics],
            "dataset_statistics": dataset_statistics.model_dump(mode="json"),
            "data_quality_issues": [issue.model_dump(mode="json") for issue in issues],
        }
        semantic_checksum = _stable_hash(semantic_payload)
        finished = datetime.now(timezone.utc)
        elapsed = time.perf_counter() - timer
        manifest = AnalysisManifest(
            analyzer_version=ANALYZER_VERSION,
            configuration_schema_version=CONFIGURATION_SCHEMA_VERSION,
            event_schema_version=EVENT_SCHEMA_VERSION,
            effective_analysis_configuration=self.config,
            analysis_config_hash=config_hash,
            detector_versions=DETECTOR_VERSIONS,
            test_environment_id=analysis_context.test_environment_id,
            dataset_revision=analysis_context.dataset_revision,
            input_observations_checksum=input_checksum,
            semantic_result_checksum=semantic_checksum,
            execution_duration_seconds=elapsed,
            execution_started_at=started,
            execution_finished_at=finished,
        )
        return AnalysisResult(
            manifest=manifest,
            events=tuple(per_driver_events),
            driver_statistics=tuple(driver_statistics),
            dataset_statistics=dataset_statistics,
            data_quality_issues=tuple(issues),
            intervals=tuple(all_intervals) if include_intervals else (),
        )

    def _analyze_driver(
        self,
        driver_id: UUID,
        indexed: list[tuple[int, GPSObservation]],
        raw_count: int,
        invalid_count: int,
    ) -> tuple[
        list[AnalyzedEvent],
        DriverStatistics,
        list[ObservationInterval],
        list[DataQualityIssue],
    ]:
        observations_only = [observation for _, observation in indexed]
        intervals = build_intervals(indexed)
        estimate = self.sampling_estimator.estimate(
            [interval.elapsed_seconds for interval in intervals]
        )
        gap_findings = self.gap_detector.detect(
            intervals, estimate, self.config.gap_detection
        )
        gap_indices = {finding.interval_index for finding in gap_findings}
        outliers = self.outlier_detector.detect(
            observations_only,
            intervals,
            gap_indices,
            self.config.outlier_detection,
        )
        outlier_interval_indices = {
            candidate.first_interval_index + offset
            for candidate in outliers
            for offset in range(2)
        }
        unreliable_displacement_indices = {
            interval_index
            for interval_index, interval in enumerate(intervals)
            if interval.estimated_speed_kmh is not None
            and interval.estimated_speed_kmh >= self.config.outlier_detection.suspicious_speed_kmh
            and interval_index not in gap_indices
            and interval_index not in outlier_interval_indices
        }
        unreliable_displacement_speeds = {
            interval_index: intervals[interval_index].estimated_speed_kmh
            for interval_index in unreliable_displacement_indices
        }
        blocked = gap_indices | outlier_interval_indices | unreliable_displacement_indices
        stop_candidates = self.stop_detector.detect(
            observations_only,
            blocked,
            self.config.stop_detection,
        )
        stop_indices = {
            interval_index
            for stop in stop_candidates
            for interval_index in range(
                stop.first_observation_index, stop.last_observation_index
            )
        }
        movement_candidates = self.movement_detector.detect(
            intervals,
            blocked,
            stop_indices,
            self.config.movement_detection,
        )
        movement_indices = {
            interval_index
            for movement in movement_candidates
            for interval_index in range(
                movement.first_interval_index, movement.last_interval_index + 1
            )
        }

        interval_flags: dict[int, set[str]] = defaultdict(set)
        for finding in gap_findings:
            interval_flags[finding.interval_index].add("OBSERVATION_GAP")
        for candidate in outliers:
            interval_flags[candidate.first_interval_index].add("PROBABLE_GPS_OUTLIER")
            interval_flags[candidate.first_interval_index + 1].add("PROBABLE_GPS_OUTLIER")
        for interval_index, interval in enumerate(intervals):
            flags = interval_flags[interval_index]
            if (
                interval.estimated_speed_kmh is not None
                and interval.estimated_speed_kmh >= self.config.outlier_detection.suspicious_speed_kmh
            ):
                flags.add("SUSPICIOUS_SPEED")
                if interval_index in unreliable_displacement_indices:
                    flags.add("UNRELIABLE_DISPLACEMENT")
            classification = (
                ActivityClassification.OBSERVATION_GAP if interval_index in gap_indices
                else ActivityClassification.UNKNOWN if interval_index in outlier_interval_indices
                else ActivityClassification.STOP if interval_index in stop_indices
                else ActivityClassification.MOVEMENT if interval_index in movement_indices
                else ActivityClassification.UNKNOWN
            )
            usable = interval_index not in blocked
            intervals[interval_index] = interval.model_copy(update={
                "quality_flags": tuple(sorted(flags)),
                "usable_for_statistics": usable,
                "classification": classification,
                "estimated_speed_kmh": None if interval_index in blocked else interval.estimated_speed_kmh,
            })

        events: list[AnalyzedEvent] = []
        source_indexes = [source_index for source_index, _ in indexed]
        issues: list[DataQualityIssue] = []
        for finding in gap_findings:
            events.append(self._gap_event(driver_id, indexed, intervals, finding, estimate))
        for candidate in outliers:
            events.append(self._outlier_event(driver_id, indexed, candidate))
        for candidate in stop_candidates:
            events.append(self._stop_event(driver_id, indexed, candidate))
        for candidate in movement_candidates:
            events.append(self._movement_event(driver_id, indexed, intervals, candidate, estimate))

        for interval_index, interval in enumerate(intervals):
            if (
                "SUSPICIOUS_SPEED" in interval.quality_flags
                and interval_index not in blocked
            ):
                issues.append(DataQualityIssue(
                    code="SUSPICIOUS_INTERVAL_SPEED",
                    message=(
                        f"Displacement-based interval speed {_required_speed(interval):.3f} "
                        "km/h exceeds the configured review threshold; this alone does not "
                        "establish a GPS outlier."
                    ),
                    severity="WARNING",
                    input_record_index=source_indexes[interval_index],
                    driver_id=driver_id,
                    recorded_at=interval.started_at,
                ))
        for interval_index in sorted(unreliable_displacement_indices):
            interval = intervals[interval_index]
            speed = unreliable_displacement_speeds[interval_index]
            issues.append(DataQualityIssue(
                code="SUSPICIOUS_INTERVAL_SPEED",
                message=(
                    f"Displacement-based interval speed {speed:.3f} "
                    "km/h exceeds the configured review threshold; this alone does "
                    "not establish a GPS outlier."
                ),
                severity="WARNING",
                input_record_index=source_indexes[interval_index],
                driver_id=driver_id,
                recorded_at=interval.started_at,
            ))
            issues.append(DataQualityIssue(
                code="UNRELIABLE_DISPLACEMENT_INTERVAL",
                message=(
                    f"Displacement-based interval speed "
                    f"{speed:.3f} km/h meets or exceeds "
                    "the configured 150 km/h review threshold; the interval is "
                    "excluded from reliable distance, movement, and speed calculations."
                ),
                severity="WARNING",
                input_record_index=source_indexes[interval_index],
                driver_id=driver_id,
                recorded_at=interval.started_at,
            ))
        events.sort(key=lambda event: (event.started_at, event.ended_at, event.event_type))

        movement_duration = sum(
            interval.elapsed_seconds for interval in intervals
            if interval.classification == ActivityClassification.MOVEMENT
        )
        stop_duration = sum(
            interval.elapsed_seconds for interval in intervals
            if interval.classification == ActivityClassification.STOP
        )
        gap_duration = sum(
            interval.elapsed_seconds for interval in intervals
            if interval.classification == ActivityClassification.OBSERVATION_GAP
        )
        unknown_duration = sum(
            interval.elapsed_seconds for interval in intervals
            if interval.classification == ActivityClassification.UNKNOWN
        )
        movement_distance = sum(
            interval.geodesic_distance_meters for interval in intervals
            if interval.classification == ActivityClassification.MOVEMENT
        )
        movement_speed = (
            movement_distance / movement_duration * 3.6 if movement_duration > 0 else None
        )
        reliable_speeds = [
            interval.estimated_speed_kmh
            for interval in intervals
            if interval.usable_for_statistics and interval.estimated_speed_kmh is not None
        ]
        start_at = observations_only[0].recorded_at if observations_only else None
        end_at = observations_only[-1].recorded_at if observations_only else None
        horizon = (end_at - start_at).total_seconds() if start_at and end_at else 0
        stats = DriverStatistics(
            driver_id=driver_id,
            raw_observation_count=raw_count,
            accepted_observation_count=len(indexed),
            invalid_observation_count=invalid_count,
            observation_interval_count=len(intervals),
            historical_start_at=start_at,
            historical_end_at=end_at,
            observation_horizon_seconds=horizon,
            sampling_estimate=estimate,
            observed_movement_duration_seconds=movement_duration,
            observed_stop_duration_seconds=stop_duration,
            observation_gap_duration_seconds=gap_duration,
            unknown_or_unreliable_duration_seconds=unknown_duration,
            estimated_observed_movement_distance_meters=movement_distance,
            average_estimated_movement_speed_kmh=movement_speed,
            maximum_reliable_interval_speed_kmh=max(reliable_speeds) if reliable_speeds else None,
            movement_segment_count=sum(event.event_type == "MOVEMENT" for event in events),
            stop_count=sum(event.event_type == "STOP" for event in events),
            observation_gap_count=sum(event.event_type == "OBSERVATION_GAP" for event in events),
            gps_outlier_count=sum(event.event_type == "GPS_OUTLIER" for event in events),
            usable_interval_count=sum(interval.usable_for_statistics for interval in intervals),
            unusable_interval_count=sum(not interval.usable_for_statistics for interval in intervals),
        )
        if abs(
            horizon
            - movement_duration
            - stop_duration
            - gap_duration
            - unknown_duration
        ) > 1e-6:
            raise RuntimeError(f"Timeline accounting failed for driver {driver_id}")
        return events, stats, intervals, issues

    def _gap_event(
        self,
        driver_id: UUID,
        indexed: list[tuple[int, GPSObservation]],
        intervals: list[ObservationInterval],
        finding: GapFinding,
        estimate: SamplingEstimate,
    ) -> AnalyzedEvent:
        interval = intervals[finding.interval_index]
        start = indexed[finding.interval_index][1]
        end = indexed[finding.interval_index + 1][1]
        attributes = GapAttributes(
            elapsed_gap_seconds=interval.elapsed_seconds,
            displacement_meters=interval.geodesic_distance_meters,
            estimated_sampling_interval_seconds=estimate.median_interval_seconds,
            applied_gap_threshold_seconds=finding.threshold_seconds,
        )
        return _event(
            driver_id=driver_id,
            event_type="OBSERVATION_GAP",
            started_at=interval.started_at,
            ended_at=interval.ended_at,
            duration_seconds=interval.elapsed_seconds,
            distance_meters=interval.geodesic_distance_meters,
            start=start,
            end=end,
            quality=EvidenceQuality.HIGH,
            attributes=attributes,
            evidence=(_evidence(
                indexed,
                finding.interval_index,
                finding.interval_index + 1,
                "elapsed_seconds > max(minimum_gap_seconds, median_interval * multiplier)",
                ("The cause of missing observations is unknown.",),
            ),),
            algorithm_id=GAP_DETECTOR_ID,
            algorithm_version=GAP_DETECTOR_VERSION,
        )

    def _outlier_event(
        self,
        driver_id: UUID,
        indexed: list[tuple[int, GPSObservation]],
        finding: ReturnPatternFinding,
    ) -> AnalyzedEvent:
        point_index = finding.observation_index
        suspect = indexed[point_index][1]
        attributes = OutlierAttributes(
            detection_kind="ISOLATED_RETURN_COORDINATE",
            suspicious_speed_kmh=max(
            finding.left_speed_kmh,
            finding.right_speed_kmh,
            ),
            minimum_jump_meters=self.config.outlier_detection.minimum_jump_meters,
            return_distance_meters=finding.return_distance_meters,
        )
        return _event(
            driver_id=driver_id,
            event_type="GPS_OUTLIER",
            started_at=suspect.recorded_at,
            ended_at=suspect.recorded_at,
            duration_seconds=0,
            distance_meters=finding.jump_distance_meters,
            start=suspect,
            end=suspect,
            quality=EvidenceQuality.MEDIUM,
            attributes=attributes,
            evidence=(_evidence(
                indexed,
                point_index - 1,
                point_index + 1,
                "two adjacent suspicious-speed intervals with a large jump and return within radius",
                ("The original coordinate is preserved; no corrected position is inferred.",),
            ),),
            algorithm_id=OUTLIER_DETECTOR_ID,
            algorithm_version=OUTLIER_DETECTOR_VERSION,
        )

    def _stop_event(
        self,
        driver_id: UUID,
        indexed: list[tuple[int, GPSObservation]],
        finding: StopCandidate,
    ) -> AnalyzedEvent:
        first = finding.first_observation_index
        last = finding.last_observation_index
        points = [observation for _, observation in indexed[first:last + 1]]
        started = points[0].recorded_at
        ended = points[-1].recorded_at
        duration = (ended - started).total_seconds()
        attrs = StopAttributes(
            observation_count=len(points),
            center_latitude=finding.center_latitude,
            center_longitude=finding.center_longitude,
            maximum_deviation_meters=finding.maximum_deviation_meters,
            radius_meters=self.config.stop_detection.radius_meters,
            left_boundary_uncertainty=True,
            right_boundary_uncertainty=True,
        )
        quality = (
            EvidenceQuality.HIGH
            if len(points) >= self.config.stop_detection.minimum_observations + 2
            and duration >= self.config.stop_detection.minimum_duration_seconds * 2
            else EvidenceQuality.MEDIUM
        )
        return _event(
            driver_id=driver_id,
            event_type="STOP",
            started_at=started,
            ended_at=ended,
            duration_seconds=duration,
            distance_meters=None,
            start=points[0],
            end=points[-1],
            quality=quality,
            attributes=attrs,
            evidence=(_evidence(
                indexed,
                first,
                last,
                "consecutive observations remain within fixed anchor radius for minimum duration/count",
                ("Observed stationary-like positions do not establish a driver rest period.",),
            ),),
            algorithm_id=STOP_DETECTOR_ID,
            algorithm_version=STOP_DETECTOR_VERSION,
        )

    def _movement_event(
        self,
        driver_id: UUID,
        indexed: list[tuple[int, GPSObservation]],
        intervals: list[ObservationInterval],
        finding: MovementCandidate,
        estimate: SamplingEstimate,
    ) -> AnalyzedEvent:
        first_i = finding.first_interval_index
        last_i = finding.last_interval_index
        selected = intervals[first_i:last_i + 1]
        first_point = indexed[first_i][1]
        last_point = indexed[last_i + 1][1]
        duration = sum(interval.elapsed_seconds for interval in selected)
        distance = sum(interval.geodesic_distance_meters for interval in selected)
        attributes = MovementAttributes(
            interval_count=len(selected),
            estimated_distance_meters=distance,
            time_weighted_average_speed_kmh=distance / duration * 3.6,
            maximum_interval_estimated_speed_kmh=max(
                _required_speed(interval) for interval in selected
            ),
            start_latitude=first_point.latitude,
            start_longitude=first_point.longitude,
            end_latitude=last_point.latitude,
            end_longitude=last_point.longitude,
        )
        quality = (
            EvidenceQuality.HIGH
            if estimate.reliability == EvidenceQuality.HIGH
            and all(interval.usable_for_statistics for interval in selected)
            else EvidenceQuality.MEDIUM
        )
        return _event(
            driver_id=driver_id,
            event_type="MOVEMENT",
            started_at=selected[0].started_at,
            ended_at=selected[-1].ended_at,
            duration_seconds=duration,
            distance_meters=distance,
            start=first_point,
            end=last_point,
            quality=quality,
            attributes=attributes,
            evidence=(_evidence(
                indexed,
                first_i,
                last_i + 1,
                "contiguous usable intervals meet minimum displacement-speed and segment-duration thresholds",
                ("Distance is geodesic displacement, not actual road distance.",),
            ),),
            algorithm_id=MOVEMENT_DETECTOR_ID,
            algorithm_version=MOVEMENT_DETECTOR_VERSION,
        )


def _event(
    *,
    driver_id: UUID,
    event_type: Literal["MOVEMENT", "STOP", "OBSERVATION_GAP", "GPS_OUTLIER"],
    started_at: datetime,
    ended_at: datetime,
    duration_seconds: float,
    distance_meters: float | None,
    start: GPSObservation,
    end: GPSObservation,
    quality: EvidenceQuality,
    attributes: MovementAttributes | StopAttributes | GapAttributes | OutlierAttributes,
    evidence: tuple[EvidenceReference, ...],
    algorithm_id: str,
    algorithm_version: str,
) -> AnalyzedEvent:
    payload = {
        "driver_id": str(driver_id),
        "event_type": event_type,
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "duration_seconds": duration_seconds,
        "distance_meters": distance_meters,
        "start_coordinates": [start.latitude, start.longitude],
        "end_coordinates": [end.latitude, end.longitude],
        "algorithm_id": algorithm_id,
        "algorithm_version": algorithm_version,
        "attributes": attributes.model_dump(mode="json"),
        "evidence": [item.model_dump(mode="json") for item in evidence],
    }
    event_id = uuid5(NAMESPACE_URL, _canonical_json(payload))
    return AnalyzedEvent(
        event_id=event_id,
        driver_id=driver_id,
        event_type=event_type,
        started_at=started_at,
        ended_at=ended_at,
        duration_seconds=duration_seconds,
        distance_meters=distance_meters,
        start_latitude=start.latitude,
        start_longitude=start.longitude,
        end_latitude=end.latitude,
        end_longitude=end.longitude,
        evidence_quality=quality,
        attributes=attributes,
        evidence=evidence,
        algorithm_id=algorithm_id,
        algorithm_version=algorithm_version,
    )


def _required_speed(interval: ObservationInterval) -> float:
    if interval.estimated_speed_kmh is None:
        raise RuntimeError("A classified movement interval must have a usable speed")
    return interval.estimated_speed_kmh


def _evidence(
    indexed: list[tuple[int, GPSObservation]],
    first: int,
    last: int,
    rule: str,
    limitations: tuple[str, ...] = (),
) -> EvidenceReference:
    start_index, start = indexed[first]
    end_index, end = indexed[last]
    return EvidenceReference(
        observation_count=last - first + 1,
        first_observation=ObservationReference(
            observation_index=start_index, recorded_at=start.recorded_at
        ),
        last_observation=ObservationReference(
            observation_index=end_index, recorded_at=end.recorded_at
        ),
        rule=rule,
        limitations=limitations,
    )


def _remove_duplicate_timestamps(
    driver_id: UUID,
    source_rows: list[tuple[int, GPSObservation]],
) -> tuple[list[tuple[int, GPSObservation]], int, list[DataQualityIssue]]:
    by_timestamp: dict[datetime, list[tuple[int, GPSObservation]]] = defaultdict(list)
    for row in source_rows:
        by_timestamp[row[1].recorded_at].append(row)
    duplicate_times = {
        timestamp for timestamp, rows in by_timestamp.items() if len(rows) > 1
    }
    duplicate_rows = [
        row for row in source_rows if row[1].recorded_at in duplicate_times
    ]
    issues = [
        DataQualityIssue(
            code="DUPLICATE_TIMESTAMP",
            message="All observations with a duplicated driver/timestamp key were excluded.",
            severity="ERROR",
            input_record_index=duplicate_rows[0][0],
            driver_id=driver_id,
            recorded_at=timestamp,
        )
        for timestamp in sorted(duplicate_times)
    ]
    unique = [row for row in source_rows if row[1].recorded_at not in duplicate_times]
    return unique, len(duplicate_rows), issues


def _is_unordered(rows: list[tuple[int, GPSObservation]]) -> bool:
    return any(
        rows[index][1].recorded_at > rows[index + 1][1].recorded_at
        for index in range(len(rows) - 1)
    )


def _extract_driver_id(record: object) -> UUID | None:
    if isinstance(record, GPSObservation):
        return record.driver_id
    if isinstance(record, dict):
        value = record.get("driver_id")
        try:
            return UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None
    return None


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors(include_url=False)
    )


def _canonical_raw_record(record: object) -> str:
    if isinstance(record, GPSObservation):
        value: object = record.model_dump(mode="json")
    elif isinstance(record, dict):
        value = record
    else:
        value = repr(record)
    return _canonical_json(_sanitize(value))


def _sanitize(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=str,
    )


def _stable_hash(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()
