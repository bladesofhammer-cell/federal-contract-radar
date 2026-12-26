# Federal Contract Radar

Zero-key, deterministic **USASpending.gov + Federal Register** normalizer for AI agents, GovCon capture teams, and B2B regulatory compliance workflows.

- **Pure Python stdlib core** (`contracts.py`) and **zero-dependency stdio MCP server** (`mcp_server.py`)
- **Zero API keys**, **zero paid APIs**, **zero LLM calls**
- **Deterministic relevance scoring** (0–100) for target procurement and policy keywords
- **Urgency detection** (`comment_closing_soon`) for Federal Register public comment deadlines
- **FastAPI REST service** (`api.py`) with A2A v1.0 & v0.3 Agent Cards, `/llms.txt`, `/robots.txt`, OpenAPI 3.x, and optional x402 pay-per-call middleware (disabled by default)

## Core Python Functions (`contracts.py`)

```python
from contracts import (
    normalize_usaspending_awards,
    normalize_federal_register,
    fetch_recent_ai_awards,
    fetch_federal_register_notices,
)

# Offline normalization
awards = normalize_usaspending_awards(raw_usa_json, target_keywords=["artificial intelligence", "cybersecurity"])
notices = normalize_federal_register(raw_fr_json, reference_date="2026-12-26", closing_soon_days=14)

# Live keyless public API queries (15s polite timeout)
live_awards = normalize_usaspending_awards(fetch_recent_ai_awards(keyword="artificial intelligence", limit=10))
live_notices = normalize_federal_register(fetch_federal_register_notices(term="artificial intelligence", limit=10))
```

## REST API Endpoints (`api.py`)

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health`, `/v1/health` | Service health check |
| `GET` | `/v1/metrics` | Request and normalization counters |
| `POST` | `/v1/normalize-awards` | Normalize raw USASpending.gov JSON with relevance scoring |
| `POST` | `/v1/normalize-notices` | Normalize raw Federal Register JSON with `comment_closing_soon` |
| `GET` | `/v1/live-awards` | Keyless live fetch + normalize from USASpending.gov v2 |
| `GET` | `/v1/live-notices` | Keyless live fetch + normalize from Federal Register v1 |
| `GET` | `/llms.txt` | Machine-readable guide for AI agents |
| `GET` | `/robots.txt` | Crawler and discovery directives |
| `GET` | `/.well-known/agent-card.json` | A2A v1.0 Agent Card |
| `GET` | `/.well-known/agent.json` | A2A v0.3 Agent Card |
| `GET` | `/openapi.json` | OpenAPI specification |

## MCP Server (`mcp_server.py`)

Zero-dependency stdio JSON-RPC 2.0 server exposing 4 tools:
- `normalize_usaspending_awards`
- `normalize_federal_register`
- `fetch_recent_ai_awards`
- `fetch_federal_register_notices`

Add to Claude Desktop, Cursor, or any MCP client:

```json
{
  "mcpServers": {
    "federal-contract-radar": {
      "command": "python",
      "args": ["mcp_server.py"]
    }
  }
}
```

## Local Testing (Offline Only)

```bash
python -m unittest discover -s . -v
```

All tests run strictly offline against `fixtures/`.

## Deployment

Includes `Dockerfile` and `render.yaml` configured for Render Free tier. Optional `X402_ENABLED=false` by default — see `.env.example`.

## License

MIT — Copyright (c) 2026 bladesofhammer-cell

---

## Discovery & Ecosystem Links

- **Unified Hub (19 deterministic tools):** https://bladesofhammer-cell.github.io/
- **Product Catalog:** https://bladesofhammer-cell.github.io/catalog/
- **Live Sample CDN JSON Feed:** https://bladesofhammer-cell.github.io/feeds/federal-contract-radar.json
- **Source (MIT):** https://github.com/bladesofhammer-cell/federal-contract-radar
- **Local MCP Entry:** `python mcp_server.py` (zero-dependency stdio)
