import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("YANGMAO_DATA", tempfile.mktemp(suffix=".json"))

import yangmao_backend as yb


class ScoreTests(unittest.TestCase):
    def test_official_credit_scores_high(self):
        self.assertGreaterEqual(yb.score("官方免费 $100 API 额度"), 70)

    def test_virtual_relay_credit_never_high_value(self):
        # A $250 relay/公益站 balance is not spendable official credit.
        self.assertLessEqual(yb.score("某公益站送 $250 API 额度"), 20)
        self.assertLessEqual(yb.score("API中转站免费 $100 额度"), 20)

    def test_blocklist_drops_noise(self):
        self.assertEqual(yb.score("Epic 游戏免费领取"), -1)


class DedupTests(unittest.TestCase):
    def test_highest_score_wins_per_url(self):
        items = [
            {"url": "https://a.example", "score": 10},
            {"url": "https://a.example", "score": 90},
            {"url": "https://b.example", "score": 50},
        ]
        out = yb.dedup_items(items)
        self.assertEqual([i["score"] for i in out], [90, 50])


class StateTests(unittest.TestCase):
    def test_load_state_restores_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "data.json"
            data.write_text(json.dumps(
                {"updated": 123, "items": [{"title": "x"}], "sources": {}}))
            old = yb.DATA
            yb.DATA = data
            try:
                state = yb.load_state()
            finally:
                yb.DATA = old
            self.assertEqual(state["updated"], 123)
            self.assertEqual(len(state["items"]), 1)

    def test_model_analysis_unconfigured_raises(self):
        old_key, old_model = yb.LLM_API_KEY, yb.LLM_MODEL
        yb.LLM_API_KEY, yb.LLM_MODEL = "", ""
        try:
            with self.assertRaises(RuntimeError):
                yb.analyze_with_model("免费 $100 额度")
        finally:
            yb.LLM_API_KEY, yb.LLM_MODEL = old_key, old_model


if __name__ == "__main__":
    unittest.main()
