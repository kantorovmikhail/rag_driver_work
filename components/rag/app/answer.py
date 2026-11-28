from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any, Literal, TypeGuard
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from config import settings
from llm.configuration import LLMConfiguration
from llm.models import LLMProviderError
from llm.openai_provider import OpenAILLMProvider
from .clients import AnalyzerClient, CoreClient, ServiceRequestError
from .context import SYSTEM_PROMPT, SYSTEM_PROMPT_VERSION, build_evidence_context
from . import history
from retrieval.query_understanding import classify_query_intent
from retrieval.service import RetrievalError, search_retrieval


logger = logging.getLogger(__name__)
_DISTANCE_RE = re.compile(
    r"\b(?:расстояни\w*|пробег\w*|километр\w*|дистанци\w*)\b",
    re.IGNORECASE,
)
_DURATION_RE = re.compile(
    r"\b(?:длительност\w*|сколько\s+времени|час\w*|минут\w*)\b",
    re.IGNORECASE,
)
_EVENT_TYPE_MAP = {
    "MOVEMENT_SEGMENT": "MOVEMENT",
    "STOP_EVENT": "STOP",
    "OBSERVATION_GAP": "OBSERVATION_GAP",
    "GPS_OUTLIER": "GPS_OUTLIER",
}
_ANALYZER_DOCUMENT_TYPES = {
    "POSSIBLE_SPEEDING",
    "CITY_VISIT",
    "CITY_PROXIMITY",
}
_POSITIVE_SPEEDING_CLAIM_RE = re.compile(
    r"(?:превыс\w*|превыш\w*|наруш(?:ил|или|ал|ала|ают).{0,20}скорост|"
    r"случа.{0,20}превыш|speeding|exceed\w*.{0,20}speed|"
    r"обнаружен.{0,20}превыш)",
    re.IGNORECASE,
)
_SAFE_SPEEDING_LIMITATION_RE = re.compile(
    r"(?:"
    r"(?:в\s+(?:найденных|полученных|извлеч[её]нных)\s+документах\s+)?"
    r"(?:недостаточно|нет)\s+(?:доказательств|данных|сведений|информации)"
    r"\s+(?:о\s+|для\s+описания\s+(?:случаев\s+)?)?(?:возможн\w*\s+)?превышени\w*\s+скорости"
    r"|(?:полученные|найденные|извлеч[её]нные)\s+документы\s+не\s+(?:содержат|подтверждают)"
    r"\s+(?:доказательств\s+)?(?:возможн\w*\s+)?превышени\w*\s+скорости"
    r"|это\s+не\s+означает,?\s+что\s+превышени\w*\s+скорости\s+(?:отсутствовали|не\s+было)"
    r"|(?:the\s+)?retrieved\s+documents\s+do\s+not\s+(?:provide|contain|establish)"
    r"\s+(?:sufficient\s+)?(?:evidence\s+of\s+)?(?:possible\s+)?speeding(?:\s+events)?"
    r"|(?:there\s+is\s+)?(?:insufficient|no)\s+evidence\s+of\s+(?:possible\s+)?speeding(?:\s+events)?"
    r"|this\s+does\s+not\s+(?:prove|mean)\s+that\s+speeding\s+did\s+not\s+occur"
    r")",
    re.IGNORECASE,
)


def _has_unverified_speeding_mention(answer: str) -> bool:
    # Only exempt whole, narrowly specified evidence-limit statements.
    return any(
        _POSITIVE_SPEEDING_CLAIM_RE.search(sentence)
        and not _SAFE_SPEEDING_LIMITATION_RE.fullmatch(sentence.strip())
        for sentence in re.split(r"[.!?;\n]+", answer)
        if sentence.strip()
    )


def _localized(query: str, english: str, russian: str) -> str:
    return russian if re.search(r"[А-Яа-яЁё]", query) else english


class GeneratedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=12000)
    citations: list[str] = Field(min_length=1, max_length=40)
    confidence: Literal["LOW", "MEDIUM", "HIGH"]
    limitations: list[str] = Field(default_factory=list, max_length=20)


def answer_query(
    test_id: str,
    payload: dict[str, Any],
    *,
    core: CoreClient,
    analyzer: AnalyzerClient,
    provider: Any | None = None,
) -> dict[str, Any]:
    request_id = str(uuid4())
    answer_started = time.perf_counter()
    request_validation_started = time.perf_counter()
    query = payload["query"]
    intent = classify_query_intent(query)
    structured = payload.get("query_mode", "semantic") == "advanced" and intent["mode"] == "STRUCTURED_AGGREGATION"
    request_validation_ms = (time.perf_counter() - request_validation_started) * 1000
    retrieval_started = time.perf_counter()
    try:
        retrieval = search_retrieval(
            test_id,
            payload,
            core=core,
            analyzer=analyzer,
            skip_vector_search=structured,
            per_driver_top_k=not structured,
        )
    except RetrievalError:
        raise
    retrieval_elapsed_ms = (time.perf_counter() - retrieval_started) * 1000

    if structured:
        result = _answer_aggregation(request_id, payload, retrieval, analyzer, core)
    elif retrieval["diagnostics"]["eligible_document_count"] == 0:
        result = _no_evidence_answer(request_id, payload, retrieval)
    else:
        result = _answer_from_retrieved_documents(
            request_id,
            payload,
            retrieval,
            provider,
        )

    freshness_started = time.perf_counter()
    try:
        final_retrieval = search_retrieval(
            test_id,
            payload,
            core=core,
            analyzer=analyzer,
            skip_vector_search=True,
        )
    except RetrievalError:
        raise
    if (
        final_retrieval["dataset_revision"] != retrieval["dataset_revision"]
        or final_retrieval["corpus"] != retrieval["corpus"]
        or final_retrieval["embedding_index"] != retrieval["embedding_index"]
    ):
        raise RetrievalError(
            409,
            "SOURCE_CHANGED_DURING_ANSWER",
            "The selected source corpus or embedding index changed while the answer was being prepared.",
        )
    freshness_revalidation_ms = (time.perf_counter() - freshness_started) * 1000
    timing = result["diagnostics"].setdefault("timing_ms", {})
    context = result["diagnostics"].get("context", {})
    generation = result["diagnostics"].get("generation", {})
    timing.update({
        "request_validation": round(request_validation_ms, 3),
        "retrieval_total": round(retrieval_elapsed_ms, 3),
        "freshness_revalidation": round(freshness_revalidation_ms, 3),
        "context_construction": context.get("context_construction_ms"),
        "local_token_counting": context.get("local_token_counting_ms"),
        "llm_provider_request": generation.get("latency_ms"),
        "response_parsing_validation": generation.get("response_parsing_validation_ms"),
    })
    persistence_started = time.perf_counter()
    try:
        history.save_answer(test_id, result)
    except (ValueError, RuntimeError) as error:
        logger.exception("Could not persist RAG answer history; request_id=%s", request_id)
        raise RetrievalError(
            503,
            "ANSWER_HISTORY_UNAVAILABLE",
            "The answer was generated but could not be saved to history.",
        ) from error
    answer_history_persistence_ms = (time.perf_counter() - persistence_started) * 1000
    total_backend_ms = (time.perf_counter() - answer_started) * 1000
    timing.update({
        "answer_history_persistence": round(answer_history_persistence_ms, 3),
        "total_backend": round(total_backend_ms, 3),
        "answer_total": round(total_backend_ms, 3),
    })
    return result


def _answer_aggregation(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    analyzer: AnalyzerClient,
    core: CoreClient,
) -> dict[str, Any]:
    query = payload["query"]
    filters = retrieval["diagnostics"]["effective_filters"]
    corpus = retrieval["corpus"]
    test_id = retrieval["test_id"]
    analysis_run_id = _find_analysis_run(analyzer, test_id, corpus["corpus_id"])
    document_types = filters["document_types"]
    if len(document_types) > 1:
        return _unsupported_aggregation(
            request_id, payload, retrieval,
            "An exact calculation across multiple evidence types is not supported in one request.",
        )
    document_type = document_types[0] if document_types else None
    if document_type in _ANALYZER_DOCUMENT_TYPES:
        return _aggregate_corpus_documents(
            request_id, payload, retrieval, analyzer, core, analysis_run_id, document_type
        )

    measure = _measure(query)
    if measure in {"distance", "duration"} and document_type != "MOVEMENT_SEGMENT":
        return _unsupported_aggregation(
            request_id, payload, retrieval,
            "For an exact distance or duration calculation, select movement for one driver and time period.",
        )
    if document_type not in _EVENT_TYPE_MAP and document_type is not None:
        return _unsupported_aggregation(
            request_id, payload, retrieval,
            "A complete structured event source is not available for the selected document type.",
        )

    event_types = (
        [_EVENT_TYPE_MAP[document_type]]
        if document_type
        else list(_EVENT_TYPE_MAP.values())
    )
    if measure in {"distance", "duration"} and len(event_types) != 1:
        return _unsupported_aggregation(
            request_id, payload, retrieval,
            "Specify one event type to avoid double-counting.",
        )

    event_rows: list[dict[str, Any]] = []
    for event_type in event_types:
        event_rows.extend(analyzer.list_run_events(
            test_id,
            analysis_run_id,
            driver_id=(filters["driver_ids"][0] if len(filters["driver_ids"]) == 1 else None),
            event_type=event_type,
            start_at=filters["time_range"]["start_at"],
            end_at=filters["time_range"]["end_at"],
            evidence_quality=(
                filters["evidence_qualities"][0]
                if len(filters["evidence_qualities"]) == 1
                else None
            ),
        ))
    matching = _filter_event_rows(event_rows, filters)
    return _aggregate_events(
        request_id,
        payload,
        retrieval,
        analysis_run_id,
        event_types,
        matching,
        measure,
    )


def _aggregate_events(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    analysis_run_id: str,
    event_types: list[str],
    rows: list[dict[str, Any]],
    measure: str,
) -> dict[str, Any]:
    if measure == "distance":
        partial = [
            row for row in rows
            if not _event_fully_inside(row, retrieval["diagnostics"]["effective_filters"]["time_range"])
        ]
        if partial:
            return _unsupported_aggregation(
                request_id,
                payload,
                retrieval,
                _localized(
                    payload["query"],
                    "Some movement events cross the period boundary; exact distance for a partial interval is unavailable.",
                    "Часть событий движения пересекает границу периода; точное расстояние для частичного интервала недоступно.",
                ),
            )
        distance_values: list[float] = []
        for row in rows:
            distance = row.get("distance_meters")
            if not _valid_number(distance):
                return _unsupported_aggregation(
                    request_id, payload, retrieval, "Distance is missing for some events."
                )
            distance_values.append(float(distance))
        value = sum(distance_values)
        unit = "meters"
        answer = _localized(
            payload["query"],
            f"Published data estimates a total movement distance of {value / 1000:.2f} km.",
            f"По опубликованным данным суммарное оценённое расстояние движения: {value / 1000:.2f} км.",
        )
    elif measure == "duration":
        interval = retrieval["diagnostics"]["effective_filters"]["time_range"]
        value = sum(_overlap_seconds(row, interval) for row in rows)
        unit = "seconds"
        answer = _localized(
            payload["query"],
            f"Total movement duration in the selected period is {value / 3600:.2f} hours.",
            f"Суммарная длительность движения в выбранном периоде: {value / 3600:.2f} ч.",
        )
    else:
        value = len(rows)
        unit = "events"
        answer = _localized(
            payload["query"],
            f"Found {value} events in the selected published data.",
            f"Количество найденных событий в выбранных данных: {value}.",
        )
    reference = {
        "citation_id": "S1",
        "source_type": "ANALYZER_EVENTS",
        "analysis_run_id": analysis_run_id,
        "event_types": event_types,
        "event_ids": [str(row["event_id"]) for row in rows if row.get("event_id")],
        "event_count": len(rows),
        "measure": measure,
        "value": value,
        "unit": unit,
        "complete_source_enumerated": True,
    }
    return _answer_result(
        request_id,
        payload,
        retrieval,
        outcome="COMPLETED" if rows else "NO_EVIDENCE",
        answer=answer if rows else "No matching records were found in the selected published analysis data.",
        citations=[reference],
        limitations=[
            "Top-K retrieval does not guarantee complete evidence; this answer uses the full structured Analyzer source.",
            "Distance is an Analyzer estimate from GPS and is not prorated for partial events.",
            "Duration is summed across driver events and can exceed elapsed calendar time when drivers move simultaneously.",
        ] if measure in {"distance", "duration"} else [
            "This calculation uses the complete set of published Analyzer records, not Top-K results."
        ],
        generation={"provider_id": None, "request_count_including_retries": 0, "input_tokens": None, "output_tokens": None},
    )


def _aggregate_corpus_documents(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    analyzer: AnalyzerClient,
    core: CoreClient,
    analysis_run_id: str,
    document_type: str,
) -> dict[str, Any]:
    filters = retrieval["diagnostics"]["effective_filters"]
    rows = analyzer.list_corpus_documents(
        retrieval["test_id"],
        retrieval["corpus"]["corpus_id"],
        driver_id=(filters["driver_ids"][0] if len(filters["driver_ids"]) == 1 else None),
        document_type=document_type,
        start_at=filters["time_range"]["start_at"],
        end_at=filters["time_range"]["end_at"],
        evidence_quality=(
            filters["evidence_qualities"][0]
            if len(filters["evidence_qualities"]) == 1
            else None
        ),
    )
    matching = _filter_document_rows(rows, filters)
    value = len(matching)
    distinct_source_ids = sorted({
        source_id
        for row in matching
        for source_id in (
            row.get("source_event_ids", [])
            or row.get("source_interval_ids", [])
        )
        if isinstance(source_id, str)
    })
    per_driver: dict[str, dict[str, Any]] = {}
    if document_type == "POSSIBLE_SPEEDING":
        try:
            directory = core.get_drivers(retrieval["test_id"])
        except ServiceRequestError as error:
            raise RetrievalError(error.status_code, error.code, error.safe_message) from error
        if (
            directory.get("test_id") != retrieval["test_id"]
            or directory.get("dataset_revision") != retrieval["dataset_revision"]
            or not isinstance(directory.get("drivers"), list)
        ):
            raise RetrievalError(409, "DRIVER_DIRECTORY_STALE", "The Core driver directory does not match the selected dataset revision.")
        for driver in directory["drivers"]:
            driver_id = str(driver.get("driver_id", ""))
            if driver_id:
                per_driver[driver_id] = {
                    "driver_id": driver_id,
                    "driver_code": driver.get("driver_code"),
                    "driver_display_name": driver.get("display_name"),
                    "count": 0,
                    "document_ids": [],
                    "source_event_ids": [],
                    "source_interval_ids": [],
                }
    for row in matching:
        driver_id = str(row.get("driver_id", ""))
        if not driver_id:
            continue
        entry = per_driver.setdefault(driver_id, {
            "driver_id": driver_id,
            "driver_code": row.get("driver_code"),
            "driver_display_name": row.get("driver_display_name"),
            "count": 0,
            "document_ids": [],
            "source_event_ids": [],
            "source_interval_ids": [],
        })
        document_id = row.get("document_id")
        if isinstance(document_id, str):
            entry["document_ids"].append(document_id)
        for key in ("source_event_ids", "source_interval_ids"):
            values = row.get(key, [])
            if isinstance(values, list):
                entry[key].extend(
                    str(value) for value in values if isinstance(value, str)
                )
    if document_type == "POSSIBLE_SPEEDING":
        counts: list[dict[str, Any]] = []
        selected_driver_ids = set(filters["driver_ids"])
        for driver_id, entry in per_driver.items():
            if selected_driver_ids and driver_id not in selected_driver_ids:
                continue
            document_ids = sorted(set(entry["document_ids"]))
            source_event_ids = sorted(set(entry["source_event_ids"]))
            source_interval_ids = sorted(set(entry["source_interval_ids"]))
            evidence_ids = (
                source_event_ids
                or source_interval_ids
                or document_ids
            )
            entry["count"] = len(evidence_ids)
            counts.append(entry)
        counts.sort(
            key=lambda item: (
                -item["count"],
                str(item["driver_display_name"] or ""),
                item["driver_id"],
            )
        )
        tied_counts = {
            item["count"] for item in counts
        }
        answer = (
            "Counted possible-speeding documents by driver using the complete "
            "published corpus; each distinct source event/interval/document "
            "identity is counted once."
        )
        value = sum(item["count"] for item in counts)
        reference = {
            "citation_id": "S1",
            "source_type": "PUBLISHED_ANALYZER_DOCUMENTS",
            "analysis_run_id": analysis_run_id,
            "document_type": document_type,
            "document_ids": [
                document_id
                for item in counts
                for document_id in item["document_ids"]
            ],
            "source_event_ids": distinct_source_ids,
            "event_count": value,
            "per_driver_event_counts": counts,
            "tied_counts": sorted(tied_counts),
            "complete_source_enumerated": True,
        }
        return _answer_result(
            request_id,
            payload,
            retrieval,
            outcome="COMPLETED" if value else "NO_EVIDENCE",
            answer=(
                answer if value else _localized(
                    payload["query"],
                    "No possible-speeding events were detected in the complete matching published evidence. "
                    "This does not prove compliance with speed limits.",
                    "В полном наборе соответствующих опубликованных данных не обнаружено событий возможного превышения скорости. "
                    "Это не доказывает соблюдение скоростного режима.",
                )
            ),
            citations=[reference],
            limitations=[
                "Top-K retrieval does not guarantee complete evidence; this count uses the full published Analyzer collection.",
                "Distinct source event/interval/document identities are counted, not movement chunks or hierarchy summaries.",
                "Raw event counts are not events per hour or per kilometer.",
                "POSSIBLE_SPEEDING is a possible signal, not a confirmed legal violation.",
            ],
            generation={"provider_id": None, "request_count_including_retries": 0, "input_tokens": None, "output_tokens": None},
        )
    reference = {
        "citation_id": "S1",
        "source_type": "PUBLISHED_ANALYZER_DOCUMENTS",
        "analysis_run_id": analysis_run_id,
        "document_type": document_type,
        "document_ids": [str(row["document_id"]) for row in matching if row.get("document_id")],
        "source_event_ids": distinct_source_ids,
        "event_count": value,
        "complete_source_enumerated": True,
    }
    return _answer_result(
        request_id,
        payload,
        retrieval,
        outcome="COMPLETED" if value else "NO_EVIDENCE",
        answer=(
            f"The published collection contains {value} documents of type {document_type}."
            if value
            else f"No documents of type {document_type} were found in the published collection."
        ),
        citations=[reference],
        limitations=[
            "Top-K retrieval does not guarantee complete evidence; this count uses the full published Analyzer collection.",
            "Analyzer output is not a Ground Truth evaluation.",
            "POSSIBLE_SPEEDING is a possible signal, not a confirmed violation.",
        ] if document_type == "POSSIBLE_SPEEDING" else [
            "Top-K retrieval does not guarantee complete evidence; this count uses the full published Analyzer collection.",
            "Analyzer output is not a Ground Truth evaluation.",
        ],
        generation={"provider_id": None, "request_count_including_retries": 0, "input_tokens": None, "output_tokens": None},
    )


def _answer_from_retrieved_documents(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    provider: Any | None,
) -> dict[str, Any]:
    documents = retrieval["documents"]
    if not documents:
        return _no_evidence_answer(request_id, payload, retrieval)
    try:
        configuration = LLMConfiguration.from_settings(settings)
    except ValidationError as error:
        raise RetrievalError(
            503,
            "INVALID_LLM_CONFIGURATION",
            "The server-side text-generation configuration is invalid.",
        ) from error
    try:
        evidence, context_diagnostics = build_evidence_context(
            payload["query"],
            documents,
            model_id=configuration.model_id,
            output_token_reserve=configuration.max_output_tokens,
            expected_driver_ids=retrieval["diagnostics"]["effective_filters"]["driver_ids"],
            expected_document_types=retrieval["diagnostics"]["effective_filters"]["document_types"],
        )
    except (ValueError, RuntimeError) as error:
        raise RetrievalError(503, "TOKENIZER_UNAVAILABLE", "The local context tokenizer is unavailable.") from error
    if not evidence:
        raise RetrievalError(422, "CONTEXT_BUDGET_EXCEEDED", "No retrieved evidence fits the safe context budget.")
    context_diagnostics["evidence"] = evidence
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps({
            "question": payload["query"],
            "evidence": evidence,
            "evidence_coverage": {
                "requested_document_types": context_diagnostics["requested_document_types"],
                "missing_document_types_in_top_k": context_diagnostics["coverage_missing_document_types"],
                "missing_driver_ids_in_top_k": context_diagnostics["coverage_missing_driver_ids"],
                "complete_dataset_enumerated": False,
            },
        }, ensure_ascii=False)},
    ]
    generation_started = time.perf_counter()
    try:
        selected_provider = provider if provider is not None else OpenAILLMProvider(configured=settings)
        generation = selected_provider.generate(messages, configuration)
    except LLMProviderError as error:
        status = 503 if error.code == "CREDENTIALS_NOT_CONFIGURED" else 502
        raise RetrievalError(status, error.code, error.safe_message, error.as_dict()) from error
    generation_elapsed_ms = (time.perf_counter() - generation_started) * 1000
    parsing_started = time.perf_counter()
    try:
        generated = GeneratedAnswer.model_validate_json(generation.text)
    except ValidationError as error:
        raise RetrievalError(
            502,
            "INVALID_GENERATION_SCHEMA",
            "The language model returned an answer that does not match the required schema.",
        ) from error
    citation_map = {item["citation_id"]: item for item in evidence}
    unknown = sorted(set(generated.citations) - set(citation_map))
    if unknown:
        raise RetrievalError(
            502,
            "INVALID_GENERATION_CITATIONS",
            "The language model cited evidence that was not included in its context.",
            {"unknown_citation_ids": unknown},
        )
    cited_documents = [citation_map[key] for key in dict.fromkeys(generated.citations)]
    grounding_rejection = None
    if _has_unverified_speeding_mention(generated.answer) and not any(
        document.get("document_type") == "POSSIBLE_SPEEDING"
        for document in cited_documents
    ):
        grounding_rejection = {
            "code": "UNSUPPORTED_SPEEDING_CLAIM",
            "message": "The generated answer made a speeding claim without a cited POSSIBLE_SPEEDING document.",
            "cited_document_types": sorted({
                str(document["document_type"])
                for document in cited_documents
                if document.get("document_type") is not None
            }),
        }
    response_parsing_validation_ms = (time.perf_counter() - parsing_started) * 1000
    generation_diagnostics = {
        "provider_id": generation.provider_id,
        "requested_model_id": generation.requested_model_id,
        "actual_model_id": generation.actual_model_id,
        "request_count_including_retries": generation.request_count,
        "retry_count": generation.retry_count,
        "input_tokens": generation.input_tokens,
        "output_tokens": generation.output_tokens,
        "request_id": generation.request_id,
        "latency_ms": round(generation_elapsed_ms, 3),
        "response_parsing_validation_ms": round(response_parsing_validation_ms, 3),
    }
    if grounding_rejection:
        result = _answer_result(
            request_id, payload, retrieval,
            outcome="INSUFFICIENT_EVIDENCE",
            answer=_localized(
                payload["query"],
                "The retrieved documents do not provide sufficient evidence of possible speeding events. "
                "Ordinary movement observations do not establish such events. "
                "This does not prove that speeding did not occur.",
                "В найденных документах недостаточно доказательств для описания случаев возможного превышения скорости. "
                "Документы о движении сами по себе не подтверждают такие события. "
                "Это не означает, что превышения скорости отсутствовали.",
            ),
            citations=[],
            limitations=[_localized(
                payload["query"],
                "Retrieved Top-K evidence does not establish complete dataset coverage.",
                "Найденные документы Top-K не охватывают гарантированно весь набор данных.",
            )],
            generation=generation_diagnostics,
            confidence="LOW",
            context_diagnostics=context_diagnostics,
        )
        result["diagnostics"]["execution_path"] = "semantic_search_llm_grounding_fallback"
        result["diagnostics"]["grounding_fallback"] = grounding_rejection
        return result
    selected = [citation_map[key] for key in dict.fromkeys(generated.citations)]
    return _answer_result(
        request_id,
        payload,
        retrieval,
        outcome="COMPLETED",
        answer=generated.answer,
        citations=selected,
        limitations=list(dict.fromkeys([
            *generated.limitations,
            "Retrieved Top-K evidence is incomplete and cannot establish dataset-wide frequencies, totals, or rankings.",
            *(
                ["Some selected drivers are not represented in the context; this does not prove that no events exist."]
                if context_diagnostics["coverage_missing_driver_ids"]
                else []
            ),
            *(
                [
                    "Top-K does not include documents of these types: "
                    + ", ".join(context_diagnostics["coverage_missing_document_types"])
                    + "; their absence from these results does not prove that such events do not exist."
                ]
                if context_diagnostics["coverage_missing_document_types"]
                else []
            ),
        ])),
        generation=generation_diagnostics,
        confidence=(
            "LOW"
            if context_diagnostics["coverage_missing_driver_ids"]
            or context_diagnostics["coverage_missing_document_types"]
            else generated.confidence
        ),
        context_diagnostics=context_diagnostics,
    )


def _no_evidence_answer(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
) -> dict[str, Any]:
    return _answer_result(
        request_id,
        payload,
        retrieval,
        outcome="NO_EVIDENCE",
        answer=_localized(
            payload["query"],
            "No matching evidence was retrieved from the published documents.",
            "В опубликованных документах не найдено подходящих доказательств.",
        ),
        citations=[],
        limitations=["The language model was not called because no matching documents were found."],
        generation={"provider_id": None, "request_count_including_retries": 0, "input_tokens": None, "output_tokens": None},
    )


def _unsupported_aggregation(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    return _answer_result(
        request_id,
        payload,
        retrieval,
        outcome="INSUFFICIENT_EVIDENCE",
        answer=reason,
        citations=[],
        limitations=[
            "Top-K retrieval does not guarantee complete data.",
            "An exact count or total requires a complete matching structured source.",
        ],
        generation={"provider_id": None, "request_count_including_retries": 0, "input_tokens": None, "output_tokens": None},
    )


def _answer_result(
    request_id: str,
    payload: dict[str, Any],
    retrieval: dict[str, Any],
    *,
    outcome: str,
    answer: str,
    citations: list[dict[str, Any]],
    limitations: list[str],
    generation: dict[str, Any],
    confidence: str = "HIGH",
    context_diagnostics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    query_intent = retrieval["diagnostics"].get("query_intent", {})
    if payload.get("query_mode", "semantic") == "advanced" and query_intent.get("mode") == "STRUCTURED_AGGREGATION":
        execution_path = "structured_analyzer_calculation"
    elif generation.get("provider_id"):
        execution_path = "semantic_search_and_llm"
    else:
        execution_path = "semantic_search_without_llm"
    retrieved_documents = [
        {
            key: document.get(key)
            for key in (
                "rank",
                "document_id",
                "document_type",
                "driver_id",
                "driver_code",
                "driver_display_name",
                "title",
                "content",
                "started_at",
                "ended_at",
                "cosine_distance",
                "cosine_similarity",
            )
            if document.get(key) is not None
        }
        for document in retrieval.get("documents", [])
    ]
    return {
        "request_id": request_id,
        "outcome": outcome,
        "query": payload["query"],
        "test_id": retrieval["test_id"],
        "dataset_revision": retrieval["dataset_revision"],
        "corpus": retrieval["corpus"],
        "embedding_index": retrieval["embedding_index"],
        "answer": answer,
        "citations": citations,
        "confidence": confidence,
        "limitations": limitations,
        "diagnostics": {
            **retrieval["diagnostics"],
            "execution_path": execution_path,
            "retrieved_documents": retrieved_documents,
            "generation": generation,
            "context": context_diagnostics or {
                "included_evidence_count": len(citations),
                "context_token_count": None,
                "omitted_evidence_count": 0,
            },
            "system_prompt_version": SYSTEM_PROMPT_VERSION,
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _find_analysis_run(analyzer: AnalyzerClient, test_id: str, corpus_id: str) -> str:
    try:
        corpus = analyzer.find_corpus(test_id, corpus_id)
    except ServiceRequestError as error:
        raise RetrievalError(error.status_code, error.code, error.safe_message) from error
    run_id = (corpus or {}).get("analysis_run_id")
    try:
        return str(UUID(str(run_id)))
    except (ValueError, TypeError) as error:
        raise RetrievalError(409, "ANALYSIS_RUN_UNAVAILABLE", "The published corpus has no usable source analysis run.") from error


def _measure(query: str) -> str:
    if _DISTANCE_RE.search(query):
        return "distance"
    if _DURATION_RE.search(query):
        return "duration"
    return "count"


def _filter_event_rows(
    rows: list[dict[str, Any]],
    filters: dict[str, Any],
) -> list[dict[str, Any]]:
    result = []
    driver_ids = set(filters["driver_ids"])
    qualities = set(filters["evidence_qualities"])
    start = _parse_datetime(filters["time_range"]["start_at"])
    end = _parse_datetime(filters["time_range"]["end_at"])
    for row in rows:
        if driver_ids and str(row.get("driver_id")) not in driver_ids:
            continue
        if qualities and row.get("evidence_quality") not in qualities:
            continue
        event_start = _parse_datetime(row.get("started_at"))
        event_end = _parse_datetime(row.get("ended_at"))
        if event_start is None or event_end is None:
            continue
        if start is not None or end is not None:
            if event_start == event_end:
                if start is not None and event_start < start:
                    continue
                if end is not None and event_start >= end:
                    continue
            else:
                if start is not None and event_end <= start:
                    continue
                if end is not None and event_start >= end:
                    continue
        result.append(row)
    return result


def _filter_document_rows(
    rows: list[dict[str, Any]],
    filters: dict[str, Any],
) -> list[dict[str, Any]]:
    driver_ids = set(filters["driver_ids"])
    qualities = set(filters["evidence_qualities"])
    start = _parse_datetime(filters["time_range"]["start_at"])
    end = _parse_datetime(filters["time_range"]["end_at"])
    matching = []
    for row in rows:
        if driver_ids and str(row.get("driver_id")) not in driver_ids:
            continue
        if qualities and row.get("evidence_quality") not in qualities:
            continue
        row_start = _parse_datetime(row.get("started_at"))
        row_end = _parse_datetime(row.get("ended_at"))
        if start is not None and row_end is not None and row_end < start:
            continue
        if end is not None and row_start is not None and row_start >= end:
            continue
        matching.append(row)
    return matching


def _event_fully_inside(row: dict[str, Any], interval: dict[str, Any]) -> bool:
    start = _parse_datetime(interval["start_at"])
    end = _parse_datetime(interval["end_at"])
    event_start = _parse_datetime(row.get("started_at"))
    event_end = _parse_datetime(row.get("ended_at"))
    return (
        event_start is not None
        and event_end is not None
        and (start is None or event_start >= start)
        and (end is None or event_end <= end)
    )


def _overlap_seconds(row: dict[str, Any], interval: dict[str, Any]) -> float:
    start = _parse_datetime(interval["start_at"])
    end = _parse_datetime(interval["end_at"])
    event_start = _parse_datetime(row.get("started_at"))
    event_end = _parse_datetime(row.get("ended_at"))
    if event_start is None or event_end is None:
        return 0.0
    clipped_start = max(event_start, start) if start else event_start
    clipped_end = min(event_end, end) if end else event_end
    return max(0.0, (clipped_end - clipped_start).total_seconds())


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _valid_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
