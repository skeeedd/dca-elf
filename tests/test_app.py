import os
import sys
import unittest
from datetime import date
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app


class TestDcaElf(unittest.TestCase):
    def test_next_dca_wraps_month(self):
        got = app.next_dca(date(2026, 12, 30))
        self.assertEqual([g["date"] for g in got],
                         ["2027-01-05", "2027-01-25", "2027-02-05"])
        self.assertEqual(got[0]["in_days"], 6)

    def test_rules_answer_uses_live_brief(self):
        b = {"market": [{"symbol": "VT", "close": 150.0, "change_pct": 0.5,
                         "date": "2026-12-29"}],
             "next_dca": [{"date": "2027-01-05", "weekday": "Tue", "in_days": 6}],
             "penny_deals": [{"platform": "淘宝", "title": "x", "url": "u"}]}
        self.assertIn("2027-01-05", app.rules_answer("when do I buy?", b))
        self.assertIn("淘宝", app.rules_answer("any penny deals?", b))

    def test_connector_discovery_without_sprite(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(app.shutil, "which", return_value=None), \
                patch.object(app.os.path, "exists", return_value=False):
            self.assertEqual(app.discover_connector()["match"], "unavailable")

    def test_llm_call_sends_no_auth_header(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"choices":[{"message":{"content":"hi"}}]}'

        def fake_urlopen(req, timeout=0):
            captured["headers"] = {k.lower() for k in req.headers}
            captured["url"] = req.full_url
            return FakeResp()

        b = {"market": [], "next_dca": [], "penny_deals": []}
        with patch.object(app, "discover_connector",
                          return_value={"match": "connected",
                                        "gateway_base_url": "http://sprite.internal/v1/gateway/openrouter/conn_x"}), \
                patch.object(app.urllib.request, "urlopen", fake_urlopen):
            answer, _ = app.llm_answer("hello", b)
        self.assertEqual(answer, "hi")
        self.assertNotIn("authorization", captured["headers"])
        self.assertTrue(captured["url"].endswith("/chat/completions"))


if __name__ == "__main__":
    unittest.main()
