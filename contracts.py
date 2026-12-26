"""Pure-stdlib USASpending.gov & Federal Register contract/regulatory normalizer.

Zero external runtime dependencies. Zero API keys. Zero LLM calls.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

USASPENDING_API_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
FEDERAL_REGISTER_API_URL = "https://www.federalregister.gov/api/v1/documents.json"

DEFAULT_USER_AGENT = "FederalContractRadar/1.0 (+https://github.com/bladesofhammer-cell/federal-contract-radar)"

DEFAULT_KEYWORDS: tuple[str, ...] = (
    "artificial intelligence",
    "machine learning",
    "generative ai",
    "large language model",
    "llm",
    "ai",
    "cybersecurity",
    "cloud",
    "data analytics",
    "automation",
    "neural network",
    "computer vision",
    "natural language",
)

USASPENDING_DEFAULT_FIELDS: tuple[str, ...] = (
    "Award ID",
    "Recipient Name",
    "Award Amount",
    "Awarding Agency",
    "Awarding Sub Agency",
    "Start Date",
    "End Date",
    "Description",
    "Contract Award Type",
    "Place of Performance State Code",
    "generated_internal_id",
)

_ACTION_TYPE_MAP: tuple[tuple[str, str], ...] = (
    ("final rule", "final_rule"),
    ("interim final rule", "interim_final_rule"),
    ("proposed rule", "proposed_rule"),
    ("request for information", "rfi"),
    ("request for comment", "rfc"),
    ("notice of proposed rulemaking", "nprm"),
    ("notice", "notice"),
    ("executive order", "presidential_document"),
    ("proclamation", "presidential_document"),
    ("memorandum", "presidential_document"),
    ("correction", "correction"),
    ("withdrawal", "withdrawal"),
)

_DOC_TYPE_DEFAULT_ACTION: dict[str, str] = {
    "RULE": "final_rule",
    "PRORULE": "proposed_rule",
    "PROPOSED RULE": "proposed_rule",
    "NOTICE": "notice",
    "PRESDOCU": "presidential_document",
    "PRDOC": "presidential_document",
}

_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_WHITESPACE_RE = re.compile(r"\s+")


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = _WHITESPACE_RE.sub(" ", str(value)).strip()
    return text or None


def _parse_float(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    cleaned = re.sub(r"[^0-9.\-]", "", str(value))
    if not cleaned or cleaned in {"-", ".", "-."}:
        return 0.0
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return 0.0


def _parse_iso_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()
    match = _DATE_RE.search(text)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _format_iso_date(value: Any) -> Optional[str]:
    parsed = _parse_iso_date(value)
    return parsed.isoformat() if parsed else None


def _normalize_keywords(target_keywords: Optional[Iterable[str]]) -> list[str]:
    if target_keywords is None:
        return [kw.strip().lower() for kw in DEFAULT_KEYWORDS if kw.strip()]
    out: list[str] = []
    seen: set[str] = set()
    for kw in target_keywords:
        norm = _WHITESPACE_RE.sub(" ", str(kw)).strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _match_keywords(text: str, keywords: list[str]) -> list[str]:
    if not text or not keywords:
        return []
    haystack = f" {text.lower()} "
    matched: list[str] = []
    for kw in keywords:
        if len(kw) <= 3 and kw.isalpha():
            pattern = rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])"
            if re.search(pattern, haystack):
                matched.append(kw)
        elif kw in haystack:
            matched.append(kw)
    return matched


def _compute_relevance_score(
    *,
    matched_keywords: list[str],
    total_keywords: int,
    title_or_desc: str,
    amount: float = 0.0,
    extra_keywords: Optional[list[str]] = None,
) -> float:
    """Compute a deterministic 0-100 relevance score for target keywords."""
    if not matched_keywords:
        return 0.0

    # Base match weight: first match gives 45 pts, additional matches add up to 35 pts.
    extra_matches = max(0, len(matched_keywords) - 1)
    denominator = max(1, min(total_keywords - 1, 5))
    keyword_score = 45.0 + min(35.0, (extra_matches / denominator) * 35.0)

    # Strong bonus if exact high-signal phrase appears in title/description
    lowered = title_or_desc.lower()
    if extra_keywords and any(kw in lowered for kw in extra_keywords[:3]):
        keyword_score += 10.0

    # Mild award-size bonus (up to 10 pts, log-free deterministic tiers)
    size_bonus = 0.0
    if amount >= 100_000_000:
        size_bonus = 10.0
    elif amount >= 10_000_000:
        size_bonus = 7.0
    elif amount >= 1_000_000:
        size_bonus = 4.0
    elif amount >= 100_000:
        size_bonus = 2.0

    return round(min(100.0, keyword_score + size_bonus), 2)


def _pick(record: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in record and record[key] not in (None, ""):
            return record[key]
    return None


def _extract_naics(record: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    raw_naics = _pick(record, "NAICS Code", "naics_code", "naics", "naicsCode")
    raw_desc = _pick(
        record,
        "NAICS Description",
        "naics_description",
        "naicsDescription",
    )
    if isinstance(raw_naics, dict):
        code = _clean_text(_pick(raw_naics, "code", "naics_code"))
        desc = _clean_text(_pick(raw_naics, "description", "naics_description")) or _clean_text(raw_desc)
        return code, desc
    return _clean_text(raw_naics), _clean_text(raw_desc)


def _build_usaspending_url(record: dict[str, Any]) -> Optional[str]:
    internal_id = _clean_text(_pick(record, "generated_internal_id", "internal_id", "award_url"))
    if not internal_id:
        return None
    if internal_id.startswith(("http://", "https://")):
        return internal_id
    return f"https://www.usaspending.gov/award/{urllib.parse.quote(internal_id, safe='-_')}"


def _classify_action_type(doc_type: Optional[str], action: Optional[str], title: Optional[str]) -> str:
    combined = " ".join(part for part in (action, title) if part).lower()
    for needle, label in _ACTION_TYPE_MAP:
        if needle in combined:
            return label
    if doc_type:
        mapped = _DOC_TYPE_DEFAULT_ACTION.get(doc_type.upper().strip())
        if mapped:
            return mapped
    return "other"


def normalize_usaspending_awards(
    raw_json: Any,
    target_keywords: Optional[Iterable[str]] = None,
    min_score: float = 0.0,
) -> dict[str, Any]:
    """Normalize USASpending.gov spending_by_award JSON into clean, scored B2B records.

    Accepts either the full USASpending response dict (with a ``results`` list) or a
    raw list of award dicts.
    """
    if isinstance(raw_json, dict):
        raw_results = raw_json.get("results") or raw_json.get("awards") or []
    elif isinstance(raw_json, list):
        raw_results = raw_json
    else:
        raw_results = []

    keywords = _normalize_keywords(target_keywords)
    normalized: list[dict[str, Any]] = []

    for item in raw_results:
        if not isinstance(item, dict):
            continue

        award_id = _clean_text(_pick(item, "Award ID", "award_id", "piid", "fain", "uri")) or "UNKNOWN"
        recipient = _clean_text(_pick(item, "Recipient Name", "recipient_name", "recipient")) or "Unknown Recipient"
        agency = _clean_text(_pick(item, "Awarding Agency", "awarding_agency", "agency")) or "Unknown Agency"
        sub_agency = _clean_text(_pick(item, "Awarding Sub Agency", "awarding_sub_agency", "sub_agency"))
        award_amount = _parse_float(_pick(item, "Award Amount", "award_amount", "total_obligation", "amount"))
        naics_code, naics_description = _extract_naics(item)
        description = _clean_text(_pick(item, "Description", "description", "award_description")) or ""
        start_date = _format_iso_date(_pick(item, "Start Date", "start_date", "period_of_performance_start_date"))
        end_date = _format_iso_date(_pick(item, "End Date", "end_date", "period_of_performance_current_end_date"))
        award_type = _clean_text(_pick(item, "Contract Award Type", "Award Type", "award_type"))
        pop_state = _clean_text(
            _pick(item, "Place of Performance State Code", "place_of_performance_state", "state")
        )
        award_url = _build_usaspending_url(item)

        searchable = " ".join(
            part
            for part in (
                description,
                recipient,
                agency,
                sub_agency or "",
                naics_description or "",
                award_type or "",
            )
            if part
        )
        matched = _match_keywords(searchable, keywords)
        score = _compute_relevance_score(
            matched_keywords=matched,
            total_keywords=len(keywords),
            title_or_desc=description,
            amount=award_amount,
            extra_keywords=keywords,
        )

        if score < min_score:
            continue

        normalized.append(
            {
                "source": "usaspending",
                "award_id": award_id,
                "recipient": recipient,
                "agency": agency,
                "sub_agency": sub_agency,
                "award_amount": award_amount,
                "naics_code": naics_code,
                "naics_description": naics_description,
                "description": description,
                "start_date": start_date,
                "end_date": end_date,
                "award_type": award_type,
                "place_of_performance_state": pop_state,
                "award_url": award_url,
                "matched_keywords": matched,
                "relevance_score": score,
            }
        )

    normalized.sort(
        key=lambda row: (row["relevance_score"], row["award_amount"], row["award_id"]),
        reverse=True,
    )
    total_value = round(sum(row["award_amount"] for row in normalized), 2)

    return {
        "source": "usaspending",
        "count": len(normalized),
        "total_award_amount": total_value,
        "target_keywords": keywords,
        "awards": normalized,
    }


def _extract_agency_names(raw_agencies: Any) -> list[str]:
    if isinstance(raw_agencies, str):
        cleaned = _clean_text(raw_agencies)
        return [cleaned] if cleaned else []
    if not isinstance(raw_agencies, list):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for entry in raw_agencies:
        name: Optional[str] = None
        if isinstance(entry, dict):
            name = _clean_text(_pick(entry, "name", "raw_name", "slug"))
        elif entry is not None:
            name = _clean_text(entry)
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def normalize_federal_register(
    raw_json: Any,
    target_keywords: Optional[Iterable[str]] = None,
    reference_date: Optional[str] = None,
    closing_soon_days: int = 14,
) -> dict[str, Any]:
    """Normalize Federal Register v1 documents JSON into clean regulatory notices.

    Sets ``comment_closing_soon`` to True when ``comments_close_on`` falls within
    ``[reference_date, reference_date + closing_soon_days]``.
    """
    if isinstance(raw_json, dict):
        raw_results = raw_json.get("results") or raw_json.get("documents") or []
    elif isinstance(raw_json, list):
        raw_results = raw_json
    else:
        raw_results = []

    ref_date = _parse_iso_date(reference_date) or datetime.now(timezone.utc).date()
    keywords = _normalize_keywords(target_keywords)
    window_days = max(0, int(closing_soon_days))
    normalized: list[dict[str, Any]] = []

    for item in raw_results:
        if not isinstance(item, dict):
            continue

        doc_number = _clean_text(_pick(item, "document_number", "id")) or "UNKNOWN"
        title = _clean_text(_pick(item, "title")) or "Untitled Document"
        doc_type = _clean_text(_pick(item, "type", "document_type")) or "NOTICE"
        if doc_type.upper() == "PRESDOCU":
            doc_type = "PRDOC"
        agencies = _extract_agency_names(item.get("agencies") or item.get("agency"))
        publication_date = _format_iso_date(_pick(item, "publication_date", "published_on"))
        comments_close_dt = _parse_iso_date(_pick(item, "comments_close_on", "comment_deadline", "comments_close"))
        comments_close_on = comments_close_dt.isoformat() if comments_close_dt else None

        days_until_close: Optional[int] = None
        comment_closing_soon = False
        if comments_close_dt is not None:
            days_until_close = (comments_close_dt - ref_date).days
            comment_closing_soon = 0 <= days_until_close <= window_days

        html_url = _clean_text(_pick(item, "html_url", "url"))
        pdf_url = _clean_text(_pick(item, "pdf_url"))
        action = _clean_text(_pick(item, "action"))
        abstract = _clean_text(_pick(item, "abstract", "excerpt")) or ""
        excerpts = _clean_text(_pick(item, "excerpts")) or ""
        action_type = _classify_action_type(doc_type, action, title)

        searchable = " ".join(
            part for part in (title, abstract, excerpts, action or "", " ".join(agencies)) if part
        )
        matched = _match_keywords(searchable, keywords)
        score = _compute_relevance_score(
            matched_keywords=matched,
            total_keywords=len(keywords),
            title_or_desc=title,
            extra_keywords=keywords,
        )

        normalized.append(
            {
                "source": "federal_register",
                "document_number": doc_number,
                "title": title,
                "type": doc_type.upper(),
                "action_type": action_type,
                "action": action,
                "agencies": agencies,
                "agency": agencies[0] if agencies else "Unknown Agency",
                "publication_date": publication_date,
                "comments_close_on": comments_close_on,
                "days_until_comment_close": days_until_close,
                "comment_closing_soon": comment_closing_soon,
                "html_url": html_url,
                "pdf_url": pdf_url,
                "abstract": abstract,
                "matched_keywords": matched,
                "relevance_score": score,
            }
        )

    normalized.sort(
        key=lambda row: (
            1 if row["comment_closing_soon"] else 0,
            row["publication_date"] or "",
            row["relevance_score"],
            row["document_number"],
        ),
        reverse=True,
    )
    closing_soon_count = sum(1 for row in normalized if row["comment_closing_soon"])

    return {
        "source": "federal_register",
        "count": len(normalized),
        "closing_soon_count": closing_soon_count,
        "reference_date": ref_date.isoformat(),
        "closing_soon_days": window_days,
        "target_keywords": keywords,
        "notices": normalized,
    }


def fetch_recent_ai_awards(
    keyword: str = "artificial intelligence",
    limit: int = 10,
    timeout: int = 15,
    days_back: int = 365,
    user_agent: str = DEFAULT_USER_AGENT,
) -> dict[str, Any]:
    """Polite keyless POST fetch against USASpending.gov v2 spending_by_award endpoint."""
    safe_limit = max(1, min(int(limit), 50))
    end_dt = datetime.now(timezone.utc).date()
    start_dt = end_dt - timedelta(days=max(30, int(days_back)))

    payload = {
        "fields": list(USASPENDING_DEFAULT_FIELDS),
        "filters": {
            "keywords": [keyword],
            "award_type_codes": ["A", "B", "C", "D"],
            "time_period": [
                {
                    "start_date": start_dt.isoformat(),
                    "end_date": end_dt.isoformat(),
                }
            ],
        },
        "sort": "Award Amount",
        "order": "desc",
        "limit": safe_limit,
        "page": 1,
    }

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        USASPENDING_API_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_federal_register_notices(
    term: str = "artificial intelligence",
    limit: int = 10,
    timeout: int = 15,
    user_agent: str = DEFAULT_USER_AGENT,
) -> dict[str, Any]:
    """Polite keyless GET fetch against Federal Register v1 documents.json endpoint."""
    safe_limit = max(1, min(int(limit), 50))
    params = urllib.parse.urlencode(
        [
            ("conditions[term]", term),
            ("per_page", str(safe_limit)),
            ("order", "newest"),
            ("fields[]", "document_number"),
            ("fields[]", "title"),
            ("fields[]", "type"),
            ("fields[]", "action"),
            ("fields[]", "abstract"),
            ("fields[]", "excerpts"),
            ("fields[]", "agencies"),
            ("fields[]", "publication_date"),
            ("fields[]", "comments_close_on"),
            ("fields[]", "html_url"),
            ("fields[]", "pdf_url"),
        ]
    )
    url = f"{FEDERAL_REGISTER_API_URL}?{params}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))
