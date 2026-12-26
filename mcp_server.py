"""Zero-dependency stdio JSON-RPC 2.0 MCP server for Federal Contract Radar.

Usage:
  python mcp_server.py

Compatible with Claude Desktop, Cursor, Antigravity, and any stdio MCP client.
Requires only the Python standard library.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from contracts import (
    fetch_federal_register_notices,
    fetch_recent_ai_awards,
    normalize_federal_register,
    normalize_usaspending_awards,
)

SERVER_NAME = "federal-contract-radar"
SERVER_VERSION = "1.0.0"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "normalize_usaspending_awards",
        "description": (
            "Normalize raw USASpending.gov spending_by_award JSON into clean records "
            "with award_id, recipient, agency, award_amount, naics_code, description, "
            "start_date, end_date, and deterministic relevance_score (0-100)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_json": {
                    "description": "Raw USASpending.gov response dict (with results) or list of award objects."
                },
                "target_keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of keywords for relevance scoring.",
                },
                "min_score": {
                    "type": "number",
                    "description": "Minimum relevance_score (0-100) to include.",
                    "default": 0,
                },
            },
            "required": ["raw_json"],
        },
    },
    {
        "name": "normalize_federal_register",
        "description": (
            "Normalize raw Federal Register v1 documents JSON into clean notices with "
            "title, agency, publication_date, comments_close_on, html_url, action_type, "
            "and comment_closing_soon urgency flag."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_json": {
                    "description": "Raw Federal Register v1 response dict (with results) or list of document objects."
                },
                "target_keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of keywords for relevance scoring.",
                },
                "reference_date": {
                    "type": "string",
                    "description": "Optional ISO YYYY-MM-DD date for comment_closing_soon calculation.",
                },
                "closing_soon_days": {
                    "type": "integer",
                    "description": "Number of days ahead to flag comment_closing_soon (default 14).",
                    "default": 14,
                },
            },
            "required": ["raw_json"],
        },
    },
    {
        "name": "fetch_recent_ai_awards",
        "description": (
            "Fetch live keyless contract awards from USASpending.gov v2 API for a keyword "
            "and return normalized, relevance-scored B2B award JSON."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "Search keyword (default: artificial intelligence).",
                    "default": "artificial intelligence",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max awards to return (1-50, default 10).",
                    "default": 10,
                },
                "days_back": {
                    "type": "integer",
                    "description": "Lookback window in days (default 365).",
                    "default": 365,
                },
            },
        },
    },
    {
        "name": "fetch_federal_register_notices",
        "description": (
            "Fetch live keyless regulatory notices/rules from Federal Register v1 API for a term "
            "and return normalized JSON with comment_closing_soon urgency flags."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "term": {
                    "type": "string",
                    "description": "Search term (default: artificial intelligence).",
                    "default": "artificial intelligence",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max notices to return (1-50, default 10).",
                    "default": 10,
                },
                "closing_soon_days": {
                    "type": "integer",
                    "description": "Window in days to flag comment_closing_soon (default 14).",
                    "default": 14,
                },
            },
        },
    },
]


def _reply(msg_id: Any, result: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def _error(msg_id: Any, code: int, message: str) -> None:
    sys.stdout.write(
        json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}) + "\n"
    )
    sys.stdout.flush()


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "normalize_usaspending_awards":
        return normalize_usaspending_awards(
            args.get("raw_json", {}),
            target_keywords=args.get("target_keywords"),
            min_score=float(args.get("min_score", 0.0)),
        )
    if name == "normalize_federal_register":
        return normalize_federal_register(
            args.get("raw_json", {}),
            target_keywords=args.get("target_keywords"),
            reference_date=args.get("reference_date"),
            closing_soon_days=int(args.get("closing_soon_days", 14)),
        )
    if name == "fetch_recent_ai_awards":
        raw = fetch_recent_ai_awards(
            keyword=str(args.get("keyword", "artificial intelligence")),
            limit=int(args.get("limit", 10)),
            timeout=15,
            days_back=int(args.get("days_back", 365)),
        )
        return normalize_usaspending_awards(raw)
    if name == "fetch_federal_register_notices":
        raw = fetch_federal_register_notices(
            term=str(args.get("term", "artificial intelligence")),
            limit=int(args.get("limit", 10)),
            timeout=15,
        )
        return normalize_federal_register(
            raw,
            closing_soon_days=int(args.get("closing_soon_days", 14)),
        )
    raise ValueError(f"Unknown tool: {name}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            _error(None, -32700, "Parse error")
            continue

        msg_id = req.get("id")
        method = req.get("method", "")

        if method == "initialize":
            _reply(
                msg_id,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = req.get("params") or {}
            name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            try:
                data = handle_tool_call(name, args)
                _reply(
                    msg_id,
                    {"content": [{"type": "text", "text": json.dumps(data, indent=2)}]},
                )
            except Exception as exc:
                _reply(
                    msg_id,
                    {"content": [{"type": "text", "text": f"Tool error: {exc}"}], "isError": True},
                )
        elif msg_id is not None:
            _error(msg_id, -32601, f"Method not found: {method}")


if __name__ == "__main__":
    main()
