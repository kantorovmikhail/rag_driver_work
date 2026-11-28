from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import re
import unicodedata
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo


RESOLVER_VERSION = "deterministic-driver-resolver:1.1.0"
QUERY_UNDERSTANDING_VERSION = "deterministic-query-understanding:1.0.0"
TEMPORAL_RESOLVER_VERSION = "russian-temporal-resolver:1.0.0"
BASELINE_TIMEZONE = "Asia/Almaty"
LOCAL_TIMEZONE = ZoneInfo(BASELINE_TIMEZONE)

DOCUMENT_TYPES = {
    "MOVEMENT_SEGMENT",
    "STOP_EVENT",
    "OBSERVATION_GAP",
    "GPS_OUTLIER",
    "POSSIBLE_SPEEDING",
    "CITY_VISIT",
    "CITY_PROXIMITY",
    "TRIP_SUMMARY",
    "DAILY_SUMMARY",
    "DRIVER_PERIOD_SUMMARY",
}
EVIDENCE_QUALITIES = {"HIGH", "MEDIUM", "LOW", "UNKNOWN"}

MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
MONTHS.update({
    "январь": 1,
    "февраль": 2,
    "март": 3,
    "апрель": 4,
    "май": 5,
    "июнь": 6,
    "июль": 7,
    "август": 8,
    "сентябрь": 9,
    "октябрь": 10,
    "ноябрь": 11,
    "декабрь": 12,
})

_TOKEN_RE = re.compile(r"[\w]+(?:-[\w]+)*", re.UNICODE)
_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s+("
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")(?:\s+(\d{4}))?(?:\s+г(?:ода)?)?",
    re.IGNORECASE,
)
_COMPACT_RANGE_RE = re.compile(
    r"\bс\s+(\d{1,2})\s+по\s+(\d{1,2})\s+("
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")(?:\s+(\d{4}))?(?:\s+г(?:ода)?)?",
    re.IGNORECASE,
)
_FULL_RANGE_RE = re.compile(
    r"\bс\s+(\d{1,2})\s+("
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")(?:\s+(\d{4}))?\s+по\s+(\d{1,2})\s+("
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")(?:\s+(\d{4}))?(?:\s+г(?:ода)?)?",
    re.IGNORECASE,
)
_DATE_INDICATOR_RE = re.compile(
    r"\b(?:сегодня|вчера|позавчера|завтра|"
    r"прошл\w*\s+(?:недел\w*|месяц\w*|год\w*)|"
    r"следующ\w*\s+(?:недел\w*|месяц\w*|год\w*)|"
    r"эт(?:ой|ом|у|о)\s+(?:недел\w*|месяц\w*|год\w*)|"
    r"последн\w+\s+(?:дн\w*|недел\w*|месяц\w*)|"
    r"(?<![\w-])(?:19|20)\d{2}\b|\d{4}\s+год\w*|"
    r"(?<!\d)\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?(?!\d)|"
    r"с\s+\d{1,2}\s+по\s+\d{1,2}|"
    r"(?:январ\w*|феврал\w*|март\w*|апрел\w*|мая|май|июн\w*|июл\w*|"
    r"август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*))\b",
    re.IGNORECASE,
)
_RELATIVE_DAYS_RE = re.compile(r"\bза\s+последние\s+(\d{1,3})\s+дн\w*\b", re.IGNORECASE)
_DRIVER_CODE_RE = re.compile(r"(?<!\w)DR-[\w-]+\b", re.IGNORECASE)
_DRIVER_UUID_RE = re.compile(
    r"(?<![\w-])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![\w-])",
    re.IGNORECASE,
)
_COMPARE_RE = re.compile(r"\b(?:сравн\w*|между|оба|обоих|двух|нескольк\w*)\b", re.IGNORECASE)
_COUNT_RE = re.compile(
    r"\b(?:сколько|количеств\w*|сумм\w*|итого|всего|общ\w+\s+продолжительност\w*|"
    r"пробег\w*|километр\w*|расстояни\w*|дистанци\w*|длительност\w*|"
    r"час\w*|минут\w*|как\s+долго|чащ\w*|реже|больше\s+случа\w*|"
    r"больше\s+событ\w*)\b",
    re.IGNORECASE,
)
_EXHAUSTIVE_RE = re.compile(
    r"\b(?:все|кажд\w*|полный\s+список|полностью|перечисл\w*)\b",
    re.IGNORECASE,
)
class QueryUnderstandingError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any]) -> None:
        self.code = code
        self.details = details
        super().__init__(message)


@dataclass(frozen=True)
class TemporalFilter:
    start_at: datetime | None
    end_at: datetime | None
    diagnostics: dict[str, Any]


def _normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def _tokens(text: str) -> list[str]:
    return [_normalized(token) for token in _TOKEN_RE.findall(text)]


def _russian_name_forms(name: str) -> set[str]:
    normalized = _normalized(name)
    if not normalized or not any("а" <= char <= "я" for char in normalized):
        return {normalized} if normalized else set()

    forms = {normalized}
    if normalized.endswith(("ов", "ев", "ин")):
        stem = normalized
        forms.update({stem + "а", stem + "у", stem + "ым", stem + "е"})
    elif normalized.endswith(("ова", "ева", "ина")):
        stem = normalized[:-1]
        forms.update({stem + "ой", stem + "у", stem + "ою"})
    elif normalized.endswith(("ский", "цкий")):
        stem = normalized[:-2]
        forms.update({stem + "ого", stem + "ому", stem + "им", stem + "ом"})
    elif normalized.endswith(("ая", "яя")):
        stem = normalized[:-2]
        forms.update({stem + "ой", stem + "ую", stem + "ей"})
    elif normalized.endswith(("а", "я")):
        stem = normalized[:-1]
        if normalized.endswith("а"):
            forms.update({stem + "ы", stem + "е", stem + "у", stem + "ой"})
        else:
            forms.update({stem + "и", stem + "е", stem + "ю", stem + "ей"})
    elif normalized.endswith(("й", "ь")):
        stem = normalized[:-1]
        forms.update({stem + "я", stem + "ю", stem + "ем", stem + "е"})
    elif normalized[-1].isalpha():
        forms.update({normalized + "а", normalized + "у", normalized + "ом", normalized + "е"})
    return forms


def _driver_aliases(driver: dict[str, Any]) -> set[str]:
    aliases: set[str] = set()
    code = driver.get("driver_code")
    if isinstance(code, str) and code.strip():
        aliases.add(_normalized(code))
    for field in ("first_name", "last_name", "display_name"):
        value = driver.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        for token in _tokens(value):
            aliases.update(_russian_name_forms(token))
        full_name = " ".join(_tokens(value))
        if full_name:
            aliases.add(full_name)
    return aliases


def resolve_drivers(
    query: str,
    drivers: list[dict[str, Any]],
    explicit_driver_ids: list[UUID] | None,
) -> tuple[list[str] | None, dict[str, Any]]:
    identities: dict[str, dict[str, Any]] = {}
    alias_to_ids: dict[str, set[str]] = {}
    full_name_to_ids: dict[str, set[str]] = {}
    for driver in drivers:
        try:
            driver_id = str(UUID(str(driver["driver_id"])))
        except (KeyError, ValueError, TypeError) as error:
            raise QueryUnderstandingError(
                "DRIVER_DIRECTORY_INVALID",
                "Core returned an invalid driver directory entry.",
                {},
            ) from error
        identities[driver_id] = driver
        alias_to_ids.setdefault(driver_id, set()).add(driver_id)
        for alias in _driver_aliases(driver):
            alias_to_ids.setdefault(alias, set()).add(driver_id)
        name_parts = [
            str(driver.get(field)).strip()
            for field in ("first_name", "last_name")
            if isinstance(driver.get(field), str) and str(driver[field]).strip()
        ]
        if len(name_parts) == 2:
            for full_name in (name_parts, list(reversed(name_parts))):
                full_name_to_ids.setdefault(
                    " ".join(_tokens(" ".join(full_name))),
                    set(),
                ).add(driver_id)
        display_name = driver.get("display_name")
        if isinstance(display_name, str) and display_name.strip():
            full_name_to_ids.setdefault(" ".join(_tokens(display_name)), set()).add(driver_id)

    explicit_ids = list(dict.fromkeys(str(item) for item in explicit_driver_ids or []))
    missing_explicit = [item for item in explicit_ids if item not in identities]
    if missing_explicit:
        raise QueryUnderstandingError(
            "DRIVER_NOT_FOUND",
            "One or more structured driver IDs are not in the selected test directory.",
            {"driver_ids": missing_explicit, "resolver_version": RESOLVER_VERSION},
        )

    tokens = _tokens(query)
    token_matches: list[dict[str, Any]] = []
    for position, token in enumerate(tokens):
        if token in alias_to_ids:
            token_matches.append({
                "token": token,
                "position": position,
                "candidate_ids": sorted(alias_to_ids[token]),
            })
    full_name_matches: list[dict[str, Any]] = []
    for full_name, candidate_ids in full_name_to_ids.items():
        name_tokens = full_name.split()
        for start in range(len(tokens) - len(name_tokens) + 1):
            if tokens[start:start + len(name_tokens)] == name_tokens:
                full_name_matches.append({
                    "token": full_name,
                    "position": start,
                    "candidate_ids": sorted(candidate_ids),
                    "matched_token_count": len(name_tokens),
                })

    unknown_mentions: list[str] = []
    for match in _DRIVER_CODE_RE.finditer(query):
        if _normalized(match.group()) not in alias_to_ids:
            unknown_mentions.append(match.group())
    for match in _DRIVER_UUID_RE.finditer(query):
        if str(UUID(match.group())) not in identities:
            unknown_mentions.append(match.group())

    if unknown_mentions:
        return None, {
            "status": "NOT_FOUND",
            "candidate_drivers": [],
            "unresolved_references": unknown_mentions,
            "resolver_version": RESOLVER_VERSION,
        }

    is_comparison = bool(_COMPARE_RE.search(_normalized(query)))
    identifier_matches = [
        match for match in token_matches
        if _DRIVER_CODE_RE.fullmatch(match["token"]) or _DRIVER_UUID_RE.fullmatch(match["token"])
    ]
    matches_for_resolution = (
        full_name_matches + identifier_matches if full_name_matches else token_matches
    )
    natural_candidates = sorted({
        candidate
        for match in matches_for_resolution
        for candidate in match["candidate_ids"]
    })
    if explicit_ids:
        conflicting = [
            match for match in token_matches
            if not set(match["candidate_ids"]).intersection(explicit_ids)
        ]
        if conflicting:
            raise QueryUnderstandingError(
                "DRIVER_FILTER_CONFLICT",
                "The structured driver filter conflicts with a driver reference in the query.",
                {
                    "structured_driver_ids": explicit_ids,
                    "natural_language_matches": matches_for_resolution,
                    "resolver_version": RESOLVER_VERSION,
                },
            )
        return explicit_ids, {
            "status": "RESOLVED",
            "method": "structured_driver_ids",
            "driver_ids": explicit_ids,
            "candidate_drivers": [
                _public_driver(identities[item]) for item in explicit_ids
            ],
            "natural_language_matches": matches_for_resolution,
            "resolver_version": RESOLVER_VERSION,
        }

    if not matches_for_resolution:
        return None, {
            "status": "NOT_SPECIFIED",
            "driver_ids": [],
            "candidate_drivers": [],
            "resolver_version": RESOLVER_VERSION,
        }

    candidate_sets = [set(match["candidate_ids"]) for match in matches_for_resolution]
    common_candidates = set.intersection(*candidate_sets) if candidate_sets else set()
    if full_name_matches:
        has_ambiguous_alias = any(
            len(match["candidate_ids"]) > 1 for match in full_name_matches
        )
        if is_comparison and len(full_name_matches) > 1:
            natural_candidates = sorted({
                candidate for match in full_name_matches
                for candidate in match["candidate_ids"]
            })
        elif common_candidates:
            natural_candidates = sorted(common_candidates)
    else:
        has_ambiguous_alias = any(len(match["candidate_ids"]) > 1 for match in token_matches)
        if common_candidates:
            natural_candidates = sorted(common_candidates)
    if (
        (has_ambiguous_alias and len(natural_candidates) != 1)
        or (len(natural_candidates) > 1 and not is_comparison)
    ):
        return None, {
            "status": "AMBIGUOUS",
            "candidate_drivers": [
                _public_driver(identities[item]) for item in natural_candidates
            ],
            "matched_references": matches_for_resolution,
            "resolver_version": RESOLVER_VERSION,
        }

    return natural_candidates, {
        "status": "RESOLVED",
        "method": "exact_or_russian_inflected_name",
        "driver_ids": natural_candidates,
        "candidate_drivers": [
            _public_driver(identities[item]) for item in natural_candidates
        ],
        "matched_references": matches_for_resolution,
        "resolver_version": RESOLVER_VERSION,
    }


def _public_driver(driver: dict[str, Any]) -> dict[str, Any]:
    return {
        "driver_id": str(driver["driver_id"]),
        "driver_code": driver.get("driver_code"),
        "first_name": driver.get("first_name"),
        "last_name": driver.get("last_name"),
        "display_name": driver.get("display_name"),
    }


def resolve_document_types(
    query: str,
    explicit_types: list[str] | None,
) -> tuple[list[str] | None, dict[str, Any]]:
    normalized = _normalized(query)
    inferred: set[str] = set()
    mappings = (
        (r"\b(?:рядом\s+с\s+город\w*|близост\w*\s+к\s+город\w*|окрестност\w*)", "CITY_PROXIMITY"),
        (r"\b(?:в\s+каких\s+город\w*|какие\s+город\w*|посетил\w*|бывал\w*|были?\s+в\s+город\w*|в\s+город\w*)", "CITY_VISIT"),
        (r"\b(?:возможн\w+\s+(?:превыс\w*|превыш\w*)|превыс\w*|превыш\w*|наруш\w*\s+скоростн\w*|скоростн\w+\s+режим\w*|скорост\w+\s+выше)", "POSSIBLE_SPEEDING"),
        (r"\b(?:пропуск\w*\s+gps|gps\s+пропуск\w*|пробел\w*\s+gps|gps\s+пробел\w*)", "OBSERVATION_GAP"),
        (r"\b(?:останов\w*|останавлива\w*|стоян\w*)", "STOP_EVENT"),
        (r"\b(?:двигал\w*|движени\w*|проех\w*|ехал\w*|поездк\w*|маршрут\w*|перемещал\w*|пробег\w*|километр\w*|расстояни\w*|дистанци\w*)", "MOVEMENT_SEGMENT"),
    )
    for pattern, document_type in mappings:
        if re.search(pattern, normalized, re.IGNORECASE):
            inferred.add(document_type)

    explicit = list(dict.fromkeys(explicit_types or []))
    invalid = sorted(set(explicit) - DOCUMENT_TYPES)
    if invalid:
        raise QueryUnderstandingError(
            "INVALID_DOCUMENT_TYPE",
            "One or more document types are not supported.",
            {"unsupported_document_types": invalid},
        )
    if explicit and inferred:
        effective = sorted(set(explicit) & inferred)
        if not effective:
            raise QueryUnderstandingError(
                "DOCUMENT_TYPE_FILTER_CONFLICT",
                "The structured document type filter conflicts with the query wording.",
                {
                    "structured_document_types": explicit,
                    "inferred_document_types": sorted(inferred),
                    "query_understanding_version": QUERY_UNDERSTANDING_VERSION,
                },
            )
    else:
        effective = sorted(set(explicit) or inferred)
    return (effective or None), {
        "explicit_document_types": explicit,
        "inferred_document_types": sorted(inferred),
        "effective_document_types": effective,
        "query_understanding_version": QUERY_UNDERSTANDING_VERSION,
    }


def resolve_evidence_qualities(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    normalized = list(dict.fromkeys(value.upper() for value in values))
    invalid = sorted(set(normalized) - EVIDENCE_QUALITIES)
    if invalid:
        raise QueryUnderstandingError(
            "INVALID_EVIDENCE_QUALITY",
            "One or more evidence-quality values are not supported.",
            {"unsupported_evidence_quality": invalid},
        )
    return normalized


def _make_local_day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=LOCAL_TIMEZONE)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=LOCAL_TIMEZONE)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _calendar_date(day: int, month_name: str, year: int) -> date:
    month = MONTHS.get(_normalized(month_name))
    if month is None:
        raise ValueError("Unsupported Russian month name.")
    return date(year, month, day)


def resolve_temporal_filter(
    query: str,
    *,
    structured_start: datetime | None,
    structured_end: datetime | None,
    reference_timestamp: datetime,
) -> TemporalFilter:
    if reference_timestamp.tzinfo is None or reference_timestamp.utcoffset() is None:
        raise QueryUnderstandingError(
            "INVALID_REFERENCE_TIMESTAMP",
            "reference_timestamp must include a timezone.",
            {},
        )
    reference_utc = reference_timestamp.astimezone(timezone.utc)
    reference_local = reference_utc.astimezone(LOCAL_TIMEZONE)
    normalized = _normalized(query)
    natural_start: datetime | None = None
    natural_end: datetime | None = None
    expression: str | None = None
    expression_span: tuple[int, int] | None = None

    today_match = re.search(r"\bсегодня\b", normalized)
    yesterday_match = re.search(r"\bвчера\b", normalized)
    if today_match:
        natural_start, natural_end = _make_local_day_bounds(reference_local.date())
        expression = today_match.group(0)
        expression_span = today_match.span()
    elif yesterday_match:
        natural_start, natural_end = _make_local_day_bounds(reference_local.date() - timedelta(days=1))
        expression = yesterday_match.group(0)
        expression_span = yesterday_match.span()
    else:
        relative = _RELATIVE_DAYS_RE.search(normalized)
        if relative:
            days = int(relative.group(1))
            if not 1 <= days <= 366:
                raise QueryUnderstandingError(
                    "UNSUPPORTED_TEMPORAL_EXPRESSION",
                    "Relative day ranges must be between 1 and 366 days.",
                    {"expression": relative.group(0), "temporal_resolver_version": TEMPORAL_RESOLVER_VERSION},
                )
            natural_start = reference_utc - timedelta(days=days)
            natural_end = reference_utc
            expression = relative.group(0)
            expression_span = relative.span()
        else:
            full_range = _FULL_RANGE_RE.search(normalized)
            compact_range = _COMPACT_RANGE_RE.search(normalized)
            single_dates = list(_DATE_RE.finditer(normalized))
            try:
                if full_range:
                    start_day, start_month, start_year, end_day, end_month, end_year = full_range.groups()
                    inferred_year = int(start_year or end_year or reference_local.year)
                    start_date = _calendar_date(int(start_day), start_month, int(start_year or inferred_year))
                    end_date = _calendar_date(int(end_day), end_month, int(end_year or inferred_year))
                    if end_date < start_date:
                        raise ValueError("The end date precedes the start date.")
                    natural_start, _ = _make_local_day_bounds(start_date)
                    _, natural_end = _make_local_day_bounds(end_date)
                    expression = full_range.group(0)
                    expression_span = full_range.span()
                elif compact_range:
                    start_day, end_day, month_name, year = compact_range.groups()
                    actual_year = int(year or reference_local.year)
                    start_date = _calendar_date(int(start_day), month_name, actual_year)
                    end_date = _calendar_date(int(end_day), month_name, actual_year)
                    if end_date < start_date:
                        raise ValueError("The end date precedes the start date.")
                    natural_start, _ = _make_local_day_bounds(start_date)
                    _, natural_end = _make_local_day_bounds(end_date)
                    expression = compact_range.group(0)
                    expression_span = compact_range.span()
                elif single_dates:
                    found = single_dates[0]
                    day, month_name, year = found.groups()
                    actual_date = _calendar_date(
                        int(day), month_name, int(year or reference_local.year)
                    )
                    natural_start, natural_end = _make_local_day_bounds(actual_date)
                    expression = found.group(0)
                    expression_span = found.span()
            except (ValueError, OverflowError) as error:
                raise QueryUnderstandingError(
                    "UNSUPPORTED_TEMPORAL_EXPRESSION",
                    "The date expression is invalid or ambiguous.",
                    {
                        "expression": expression or (full_range or compact_range or single_dates[0]).group(0),
                        "reason": str(error),
                        "temporal_resolver_version": TEMPORAL_RESOLVER_VERSION,
                    },
                ) from error

    for match in _DATE_INDICATOR_RE.finditer(normalized):
        is_part_of_parsed_expression = (
            expression_span is not None
            and expression_span[0] <= match.start()
            and match.end() <= expression_span[1]
        )
        if not is_part_of_parsed_expression:
            raise QueryUnderstandingError(
                "UNSUPPORTED_TEMPORAL_EXPRESSION",
                "The query contains a temporal expression that is not supported or needs clarification.",
                {
                    "expression": match.group(0),
                    "supported_patterns": [
                        "5 января 2026 года",
                        "с 5 по 7 января 2026 года",
                        "сегодня",
                        "вчера",
                        "за последние N дней (1–366)",
                    ],
                    "temporal_resolver_version": TEMPORAL_RESOLVER_VERSION,
                },
            )

    for bound in (structured_start, structured_end):
        if bound is not None and (bound.tzinfo is None or bound.utcoffset() is None):
            raise QueryUnderstandingError(
                "INVALID_TIME_RANGE",
                "Structured time bounds must include a timezone.",
                {},
            )
    explicit_start = structured_start.astimezone(timezone.utc) if structured_start else None
    explicit_end = structured_end.astimezone(timezone.utc) if structured_end else None
    if explicit_start and explicit_end and explicit_start >= explicit_end:
        raise QueryUnderstandingError(
            "INVALID_TIME_RANGE",
            "time_range.start_at must be earlier than time_range.end_at.",
            {},
        )

    starts = [item for item in (natural_start, explicit_start) if item is not None]
    ends = [item for item in (natural_end, explicit_end) if item is not None]
    effective_start = max(starts) if starts else None
    effective_end = min(ends) if ends else None
    diagnostics = {
        "natural_language_expression": expression,
        "effective_start_at": effective_start.isoformat() if effective_start else None,
        "effective_end_at": effective_end.isoformat() if effective_end else None,
        "reference_timestamp": reference_utc.isoformat(),
        "timezone": BASELINE_TIMEZONE,
        "interval_semantics": "half-open UTC interval; document interval overlap",
        "temporal_resolver_version": TEMPORAL_RESOLVER_VERSION,
    }
    return TemporalFilter(effective_start, effective_end, diagnostics)


def classify_query_intent(query: str) -> dict[str, Any]:
    normalized = _normalized(query)
    if _COUNT_RE.search(normalized):
        mode = "STRUCTURED_AGGREGATION"
    elif _EXHAUSTIVE_RE.search(normalized):
        mode = "EXHAUSTIVE_EVIDENCE"
    else:
        mode = "SEMANTIC_EVIDENCE_LOOKUP"
    return {
        "mode": mode,
        "complete_answer_guaranteed": False,
        "limitation": (
            "Top-K semantic retrieval is not a complete structured aggregation or event enumeration."
            if mode != "SEMANTIC_EVIDENCE_LOOKUP"
            else "Top-K results are evidence candidates and do not represent the complete dataset."
        ),
        "query_understanding_version": QUERY_UNDERSTANDING_VERSION,
    }
