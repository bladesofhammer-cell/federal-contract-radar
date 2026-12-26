# Federal Contract Radar — Launch Posts

## Hacker News (Show HN)

**Title:** Show HN: Federal Contract Radar – Zero-key USASpending.gov + Federal Register normalizer & MCP server

Built a small pure-stdlib Python tool (REST API + zero-dep stdio MCP server) that turns two noisy, keyless US government APIs into clean, scored B2B JSON:

- `USASpending.gov` contract awards → normalized `award_id`, `recipient`, `agency`, `award_amount`, `naics_code`, dates, and deterministic keyword `relevance_score` (0–100)
- `Federal Register` notices/rules/PRDOCs → normalized `title`, `agencies`, `action_type`, `comments_close_on`, URLs, and a `comment_closing_soon` urgency flag

Zero API keys, zero paid aggregators, zero LLM calls. Ships with A2A v1.0/v0.3 agent cards, `/llms.txt`, OpenAPI spec, Dockerfile, and offline unittest fixtures. MIT licensed.

## X / Twitter Thread

1/ Tracking federal AI contracts and regulations shouldn't require a paid GovCon terminal or wrestling inconsistent government JSON.

Introducing **Federal Contract Radar** — a zero-key, pure-stdlib normalizer + MCP server for USASpending.gov & Federal Register.

2/ What it normalizes out of the box:
- USASpending awards: ID, recipient, agency, amount, NAICS, dates, deterministic `relevance_score`
- Federal Register notices/rules/PRDOCs: agency, action type, comment deadline, `comment_closing_soon` flag

3/ Works as a Python module, FastAPI REST service (with A2A agent cards + `/llms.txt`), or zero-dependency stdio MCP server for Claude/Cursor/agents. MIT licensed.

## LinkedIn

Government procurement and regulatory teams spend too much time normalizing raw public data before scoring an opportunity or spotting a closing comment period.

**Federal Contract Radar** is an open-source (MIT), zero-key normalizer combining **USASpending.gov** contract awards and **Federal Register** regulatory notices into a single deterministic schema—available as a pure-stdlib Python module, FastAPI service, and stdio MCP server.

Highlights:
- Deterministic 0–100 keyword relevance scoring for target AI, cloud, and cybersecurity terms
- Automated `comment_closing_soon` urgency flagging for upcoming Federal Register deadlines
- Zero paid APIs, zero keys, zero LLM hallucinations
