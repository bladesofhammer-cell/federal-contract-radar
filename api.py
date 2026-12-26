"""FastAPI service for Federal Contract Radar — USASpending.gov + Federal Register normalizer."""

from __future__ import annotations

import os
import urllib.error
from collections import Counter
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from contracts import (
    fetch_federal_register_notices,
    fetch_recent_ai_awards,
    normalize_federal_register,
    normalize_usaspending_awards,
)
from x402_payment import is_x402_enabled, x402_middleware

SERVICE_NAME = "federal-contract-radar"
SERVICE_VERSION = "1.0.0"

app = FastAPI(
    title="Federal Contract Radar API",
    version=SERVICE_VERSION,
    description=(
        "Zero-key, deterministic REST API & MCP server normalizing USASpending.gov "
        "federal contract awards and Federal Register regulatory notices into clean, "
        "keyword-scored B2B intelligence JSON for AI agents and GovCon teams."
    ),
)

app.middleware("http")(x402_middleware)

_metrics: dict[str, Any] = {
    "total_requests": 0,
    "awards_normalized": 0,
    "notices_normalized": 0,
    "live_award_fetches": 0,
    "live_notice_fetches": 0,
    "endpoint_counts": Counter(),
}


def _track(endpoint: str) -> None:
    _metrics["total_requests"] += 1
    _metrics["endpoint_counts"][endpoint] += 1


def _public_base_url(request: Request) -> str:
    configured = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


def _parse_keywords(keywords: Optional[str]) -> Optional[list[str]]:
    if not keywords:
        return None
    parsed = [item.strip() for item in keywords.split(",") if item.strip()]
    return parsed or None


def _self_skills() -> list[dict[str, Any]]:
    return [
        {
            "id": "normalize-usaspending-awards",
            "name": "Normalize USASpending.gov Awards",
            "description": (
                "Normalizes raw USASpending.gov spending_by_award JSON into clean records "
                "with award ID, recipient, agency, amount, NAICS, dates, and deterministic relevance_score."
            ),
            "tags": ["govcon", "usaspending", "contracts", "normalization"],
            "inputModes": ["application/json"],
            "outputModes": ["application/json"],
        },
        {
            "id": "normalize-federal-register",
            "name": "Normalize Federal Register Notices",
            "description": (
                "Normalizes raw Federal Register v1 documents JSON with agency, action type, "
                "comment deadline, URL, and comment_closing_soon urgency flag."
            ),
            "tags": ["regulations", "federal-register", "compliance", "normalization"],
            "inputModes": ["application/json"],
            "outputModes": ["application/json"],
        },
        {
            "id": "live-awards",
            "name": "Fetch Live Federal Contract Awards",
            "description": "Queries keyless USASpending.gov v2 API for recent contract awards by keyword and returns normalized output.",
            "tags": ["usaspending", "live", "contracts", "b2b"],
            "inputModes": ["text/plain"],
            "outputModes": ["application/json"],
        },
        {
            "id": "live-notices",
            "name": "Fetch Live Federal Register Notices",
            "description": "Queries keyless Federal Register v1 API for recent rules and notices by term and returns normalized output.",
            "tags": ["federal-register", "live", "regulations", "compliance"],
            "inputModes": ["text/plain"],
            "outputModes": ["application/json"],
        },
    ]


class NormalizeAwardsRequest(BaseModel):
    raw_json: Any = Field(..., description="Raw USASpending.gov response dict or list of award objects.")
    target_keywords: Optional[list[str]] = Field(
        default=None,
        description="Optional list of keywords for deterministic relevance scoring.",
    )
    min_score: float = Field(default=0.0, ge=0.0, le=100.0, description="Minimum relevance_score filter.")


class NormalizeNoticesRequest(BaseModel):
    raw_json: Any = Field(..., description="Raw Federal Register v1 response dict or list of document objects.")
    target_keywords: Optional[list[str]] = Field(
        default=None,
        description="Optional list of keywords for deterministic relevance scoring.",
    )
    reference_date: Optional[str] = Field(
        default=None,
        description="Optional ISO YYYY-MM-DD reference date for comment_closing_soon calculation.",
    )
    closing_soon_days: int = Field(
        default=14,
        ge=0,
        le=365,
        description="Window in days to flag comment_closing_soon.",
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/v1/health")
def health_v1() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/v1/metrics")
def get_metrics() -> dict[str, Any]:
    _track("/v1/metrics")
    return {
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "total_requests": _metrics["total_requests"],
        "awards_normalized": _metrics["awards_normalized"],
        "notices_normalized": _metrics["notices_normalized"],
        "live_award_fetches": _metrics["live_award_fetches"],
        "live_notice_fetches": _metrics["live_notice_fetches"],
        "endpoint_counts": dict(_metrics["endpoint_counts"]),
        "x402_enabled": is_x402_enabled(),
    }


@app.post("/v1/normalize-awards")
def post_normalize_awards(body: NormalizeAwardsRequest) -> dict[str, Any]:
    _track("/v1/normalize-awards")
    result = normalize_usaspending_awards(
        body.raw_json,
        target_keywords=body.target_keywords,
        min_score=body.min_score,
    )
    _metrics["awards_normalized"] += result["count"]
    return result


@app.post("/v1/normalize-notices")
def post_normalize_notices(body: NormalizeNoticesRequest) -> dict[str, Any]:
    _track("/v1/normalize-notices")
    result = normalize_federal_register(
        body.raw_json,
        target_keywords=body.target_keywords,
        reference_date=body.reference_date,
        closing_soon_days=body.closing_soon_days,
    )
    _metrics["notices_normalized"] += result["count"]
    return result


@app.get("/v1/live-awards")
def get_live_awards(
    keyword: str = Query("artificial intelligence", min_length=1, max_length=120),
    limit: int = Query(10, ge=1, le=50),
    days_back: int = Query(365, ge=30, le=1825),
    target_keywords: Optional[str] = Query(
        None,
        description="Optional comma-separated keywords for relevance scoring.",
    ),
    min_score: float = Query(0.0, ge=0.0, le=100.0),
) -> dict[str, Any]:
    _track("/v1/live-awards")
    _metrics["live_award_fetches"] += 1
    try:
        raw = fetch_recent_ai_awards(keyword=keyword, limit=limit, timeout=15, days_back=days_back)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise HTTPException(status_code=502, detail=f"USASpending.gov fetch failed: {exc}") from exc

    kws = _parse_keywords(target_keywords)
    result = normalize_usaspending_awards(raw, target_keywords=kws, min_score=min_score)
    _metrics["awards_normalized"] += result["count"]
    result["query"] = {"keyword": keyword, "limit": limit, "days_back": days_back}
    return result


@app.get("/v1/live-notices")
def get_live_notices(
    term: str = Query("artificial intelligence", min_length=1, max_length=120),
    limit: int = Query(10, ge=1, le=50),
    target_keywords: Optional[str] = Query(
        None,
        description="Optional comma-separated keywords for relevance scoring.",
    ),
    closing_soon_days: int = Query(14, ge=0, le=365),
) -> dict[str, Any]:
    _track("/v1/live-notices")
    _metrics["live_notice_fetches"] += 1
    try:
        raw = fetch_federal_register_notices(term=term, limit=limit, timeout=15)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise HTTPException(status_code=502, detail=f"Federal Register fetch failed: {exc}") from exc

    kws = _parse_keywords(target_keywords)
    result = normalize_federal_register(
        raw,
        target_keywords=kws,
        closing_soon_days=closing_soon_days,
    )
    _metrics["notices_normalized"] += result["count"]
    result["query"] = {"term": term, "limit": limit}
    return result


@app.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt(request: Request) -> str:
    base = _public_base_url(request)
    return (
        "# Federal Contract Radar API\n\n"
        "> Zero-key, deterministic REST API and stdio MCP server that normalizes "
        "USASpending.gov contract awards and Federal Register regulatory notices "
        "for AI agents, GovCon capture teams, and compliance tools.\n\n"
        "## Endpoints\n"
        f"- POST {base}/v1/normalize-awards — Normalize raw USASpending.gov spending_by_award JSON with relevance scoring.\n"
        f"- POST {base}/v1/normalize-notices — Normalize raw Federal Register v1 documents JSON with comment_closing_soon flag.\n"
        f"- GET  {base}/v1/live-awards?keyword=artificial+intelligence&limit=10 — Live keyless USASpending.gov query.\n"
        f"- GET  {base}/v1/live-notices?term=artificial+intelligence&limit=10 — Live keyless Federal Register query.\n"
        f"- GET  {base}/v1/metrics — Usage counters.\n"
        f"- GET  {base}/v1/health — Health check.\n\n"
        "## Machine-Readable Discovery\n"
        f"- A2A v1.0 Card: {base}/.well-known/agent-card.json\n"
        f"- A2A v0.3 Card: {base}/.well-known/agent.json\n"
        f"- OpenAPI Spec: {base}/openapi.json\n"
        f"- Docs: {base}/docs\n"
    )


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt(request: Request) -> str:
    base = _public_base_url(request)
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Allow: /llms.txt\n"
        "Allow: /.well-known/agent.json\n"
        "Allow: /.well-known/agent-card.json\n"
        "Allow: /openapi.json\n"
        "Allow: /docs\n\n"
        f"# LLM Guide: {base}/llms.txt\n"
        f"# A2A v1.0 Agent Card: {base}/.well-known/agent-card.json\n"
    )


@app.get("/.well-known/agent-card.json")
def agent_card_v1(request: Request) -> JSONResponse:
    base = _public_base_url(request)
    card: dict[str, Any] = {
        "name": "Federal Contract Radar",
        "description": (
            "Zero-key, deterministic USASpending.gov contract award and Federal Register "
            "regulatory notice normalizer with relevance scoring and comment-deadline urgency flags."
        ),
        "version": SERVICE_VERSION,
        "supportedInterfaces": [
            {
                "url": base,
                "protocolBinding": "HTTP+JSON",
                "protocolVersion": "1.0",
            }
        ],
        "documentationUrl": f"{base}/docs",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "securitySchemes": (
            {"x402": {"type": "apiKey", "in": "header", "name": "X-PAYMENT"}}
            if is_x402_enabled()
            else {}
        ),
        "skills": _self_skills(),
    }
    return JSONResponse(content=card)


@app.get("/.well-known/agent.json")
def agent_card_v03(request: Request) -> JSONResponse:
    base = _public_base_url(request)
    card = {
        "name": "Federal Contract Radar",
        "description": (
            "Zero-key, deterministic USASpending.gov contract award and Federal Register "
            "regulatory notice normalizer with relevance scoring and comment-deadline urgency flags."
        ),
        "url": base,
        "protocolVersion": "0.3.0",
        "version": SERVICE_VERSION,
        "documentationUrl": f"{base}/docs",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "authentication": {
            "schemes": ["x402"] if is_x402_enabled() else ["none"],
        },
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "skills": _self_skills(),
    }
    return JSONResponse(content=card)
