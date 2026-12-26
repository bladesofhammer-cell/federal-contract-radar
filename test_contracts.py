"""Offline unit tests for Federal Contract Radar (core normalizer, API, discovery, x402, MCP)."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import api
import contracts
import mcp_server

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


class TestContractsNormalizer(unittest.TestCase):
    def setUp(self) -> None:
        self.usa_raw = _load_fixture("usaspending_sample.json")
        self.fr_raw = _load_fixture("federal_register_sample.json")

    def test_normalize_usaspending_awards_fields_and_scoring(self) -> None:
        result = contracts.normalize_usaspending_awards(self.usa_raw)
        self.assertEqual(result["source"], "usaspending")
        self.assertEqual(result["count"], 3)
        self.assertAlmostEqual(result["total_award_amount"], 92950970.17, places=2)

        top = result["awards"][0]
        self.assertEqual(top["award_id"], "W911QX25C0002")
        self.assertEqual(top["recipient"], "ECS FEDERAL, LLC")
        self.assertEqual(top["agency"], "Department of Defense")
        self.assertEqual(top["sub_agency"], "Department of the Army")
        self.assertEqual(top["naics_code"], "541715")
        self.assertEqual(top["start_date"], "2025-01-30")
        self.assertEqual(top["end_date"], "2027-09-24")
        self.assertIn("artificial intelligence", top["matched_keywords"])
        self.assertIn("machine learning", top["matched_keywords"])
        self.assertIn("ai", top["matched_keywords"])
        self.assertGreater(top["relevance_score"], 70.0)
        self.assertTrue(top["award_url"].startswith("https://www.usaspending.gov/award/"))

        # String dollar amount is parsed properly
        mid = next(a for a in result["awards"] if a["award_id"] == "GS35F0119Y")
        self.assertAlmostEqual(mid["award_amount"], 2500000.50, places=2)

        # Unrelated HVAC award gets zero relevance score
        low = next(a for a in result["awards"] if a["award_id"] == "FA865026C0099")
        self.assertEqual(low["relevance_score"], 0.0)
        self.assertEqual(low["matched_keywords"], [])

    def test_normalize_usaspending_min_score_and_custom_keywords(self) -> None:
        result = contracts.normalize_usaspending_awards(
            self.usa_raw,
            target_keywords=["cybersecurity"],
            min_score=40.0,
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["awards"][0]["award_id"], "GS35F0119Y")

    def test_normalize_usaspending_accepts_list_and_empty_inputs(self) -> None:
        from_list = contracts.normalize_usaspending_awards(self.usa_raw["results"])
        self.assertEqual(from_list["count"], 3)
        self.assertEqual(contracts.normalize_usaspending_awards({})["count"], 0)
        self.assertEqual(contracts.normalize_usaspending_awards(None)["count"], 0)

    def test_normalize_usaspending_deterministic(self) -> None:
        first = contracts.normalize_usaspending_awards(self.usa_raw)
        second = contracts.normalize_usaspending_awards(self.usa_raw)
        self.assertEqual(first, second)

    def test_normalize_federal_register_urgency_and_types(self) -> None:
        result = contracts.normalize_federal_register(
            self.fr_raw,
            reference_date="2026-12-26",
            closing_soon_days=14,
        )
        self.assertEqual(result["source"], "federal_register")
        self.assertEqual(result["count"], 4)
        self.assertEqual(result["closing_soon_count"], 1)

        by_doc = {row["document_number"]: row for row in result["notices"]}

        # Due in 10 days -> closing soon, sorted first
        self.assertEqual(result["notices"][0]["document_number"], "2026-99001")
        nprm = by_doc["2026-99001"]
        self.assertTrue(nprm["comment_closing_soon"])
        self.assertEqual(nprm["days_until_comment_close"], 10)
        self.assertEqual(nprm["action_type"], "proposed_rule")
        self.assertEqual(nprm["agencies"], ["Department of Commerce", "National Institute of Standards and Technology"])

        # Past deadline (-1 day) -> NOT closing soon
        rule = by_doc["2026-99002"]
        self.assertFalse(rule["comment_closing_soon"])
        self.assertEqual(rule["days_until_comment_close"], -1)
        self.assertEqual(rule["action_type"], "final_rule")

        # Far deadline (>14 days) -> NOT closing soon
        rfi = by_doc["2026-99003"]
        self.assertFalse(rfi["comment_closing_soon"])
        self.assertEqual(rfi["action_type"], "rfi")

        # PRESDOCU normalized to PRDOC and excerpts searched
        eo = by_doc["2026-99004"]
        self.assertEqual(eo["type"], "PRDOC")
        self.assertEqual(eo["action_type"], "presidential_document")
        self.assertFalse(eo["comment_closing_soon"])
        self.assertIn("artificial intelligence", eo["matched_keywords"])

    def test_normalize_federal_register_empty_and_malformed(self) -> None:
        self.assertEqual(contracts.normalize_federal_register({})["count"], 0)
        self.assertEqual(contracts.normalize_federal_register(["bad", 123])["count"], 0)

    def test_fetch_helpers_build_requests_without_network(self) -> None:
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = b'{"results": []}'
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with mock.patch("urllib.request.urlopen", return_value=fake_resp) as mocked:
            data = contracts.fetch_recent_ai_awards(keyword="cybersecurity", limit=5, timeout=15)
            self.assertEqual(data, {"results": []})
            req = mocked.call_args[0][0]
            self.assertEqual(req.full_url, contracts.USASPENDING_API_URL)
            self.assertEqual(req.get_method(), "POST")
            body = json.loads(req.data.decode("utf-8"))
            self.assertEqual(body["filters"]["keywords"], ["cybersecurity"])
            self.assertEqual(body["limit"], 5)

        with mock.patch("urllib.request.urlopen", return_value=fake_resp) as mocked:
            data = contracts.fetch_federal_register_notices(term="ai safety", limit=7, timeout=15)
            self.assertEqual(data, {"results": []})
            req = mocked.call_args[0][0]
            self.assertTrue(req.full_url.startswith(contracts.FEDERAL_REGISTER_API_URL))
            self.assertIn("conditions%5Bterm%5D=ai+safety", req.full_url)
            self.assertIn("fields%5B%5D=comments_close_on", req.full_url)


class TestApiAndDiscovery(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(api.app)
        self.usa_raw = _load_fixture("usaspending_sample.json")
        self.fr_raw = _load_fixture("federal_register_sample.json")

    def test_health_and_discovery_endpoints(self) -> None:
        for path in ("/health", "/v1/health"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["status"], "ok")

        llms = self.client.get("/llms.txt")
        self.assertEqual(llms.status_code, 200)
        self.assertIn("/v1/normalize-awards", llms.text)

        robots = self.client.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("agent-card.json", robots.text)

        card_v1 = self.client.get("/.well-known/agent-card.json")
        self.assertEqual(card_v1.status_code, 200)
        self.assertEqual(card_v1.json()["supportedInterfaces"][0]["protocolVersion"], "1.0")

        card_v03 = self.client.get("/.well-known/agent.json")
        self.assertEqual(card_v03.status_code, 200)
        self.assertEqual(card_v03.json()["protocolVersion"], "0.3.0")

    def test_normalize_endpoints_and_metrics(self) -> None:
        r1 = self.client.post("/v1/normalize-awards", json={"raw_json": self.usa_raw, "min_score": 10})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["count"], 2)

        r2 = self.client.post(
            "/v1/normalize-notices",
            json={"raw_json": self.fr_raw, "reference_date": "2026-12-26", "closing_soon_days": 14},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["closing_soon_count"], 1)

        m = self.client.get("/v1/metrics")
        self.assertEqual(m.status_code, 200)
        self.assertGreaterEqual(m.json()["awards_normalized"], 2)

    def test_live_endpoints_mocked_offline(self) -> None:
        with mock.patch("api.fetch_recent_ai_awards", return_value=self.usa_raw):
            r = self.client.get("/v1/live-awards?keyword=artificial+intelligence&limit=3")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["count"], 3)

        with mock.patch("api.fetch_federal_register_notices", return_value=self.fr_raw):
            r = self.client.get("/v1/live-notices?term=artificial+intelligence&limit=4")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["count"], 4)

    def test_x402_gate_keeps_discovery_public(self) -> None:
        with mock.patch.dict(os.environ, {"X402_ENABLED": "true", "X402_TEST_TOKEN": "tok-ok"}, clear=False):
            self.assertEqual(self.client.get("/health").status_code, 200)
            self.assertEqual(self.client.get("/.well-known/agent-card.json").status_code, 200)
            blocked = self.client.post("/v1/normalize-awards", json={"raw_json": self.usa_raw})
            self.assertEqual(blocked.status_code, 402)
            allowed = self.client.post(
                "/v1/normalize-awards",
                json={"raw_json": self.usa_raw},
                headers={"X-PAYMENT": "tok-ok"},
            )
            self.assertEqual(allowed.status_code, 200)


class TestMcpServer(unittest.TestCase):
    def test_mcp_tool_handlers_offline(self) -> None:
        usa_raw = _load_fixture("usaspending_sample.json")
        fr_raw = _load_fixture("federal_register_sample.json")

        self.assertEqual(len(mcp_server.TOOLS), 4)
        a = mcp_server.handle_tool_call("normalize_usaspending_awards", {"raw_json": usa_raw})
        self.assertEqual(a["count"], 3)
        n = mcp_server.handle_tool_call(
            "normalize_federal_register",
            {"raw_json": fr_raw, "reference_date": "2026-12-26"},
        )
        self.assertEqual(n["closing_soon_count"], 1)

        with mock.patch("mcp_server.fetch_recent_ai_awards", return_value=usa_raw):
            la = mcp_server.handle_tool_call("fetch_recent_ai_awards", {"limit": 3})
            self.assertEqual(la["count"], 3)

        with mock.patch("mcp_server.fetch_federal_register_notices", return_value=fr_raw):
            ln = mcp_server.handle_tool_call("fetch_federal_register_notices", {"limit": 4})
            self.assertEqual(ln["count"], 4)

        with self.assertRaises(ValueError):
            mcp_server.handle_tool_call("does_not_exist", {})


if __name__ == "__main__":
    unittest.main()
