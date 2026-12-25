from contextlib import closing
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yangmao_backend as yb


class RefreshTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name) / "data.json"
        self.old = {"updated": 123, "items": [{"title": "old"}], "sources": {}}
        self.data.write_text(json.dumps(self.old))
        config = patch.multiple(yb, DATA=self.data, state=self.old.copy(),
                                FETCHERS=[("feed", Mock(side_effect=OSError("detail")))])
        config.start()
        self.addCleanup(config.stop)

    def test_outage_preserves_snapshot(self):
        with patch("builtins.print") as log:
            yb.refresh_once()
        self.assertEqual(json.loads(self.data.read_text()), self.old)
        self.assertEqual(yb.state["updated"], 123)
        self.assertEqual(yb.state["items"], self.old["items"])
        self.assertIn("err", yb.state["sources"]["feed"])
        self.assertNotIn("detail", str(log.call_args_list) + str(yb.state))

    def test_partial_success_and_restart(self):
        item = yb.mk("免费 API", "https://example.org", "ok", None)
        yb.FETCHERS.append(("ok", lambda: [item]))
        yb.refresh_once()
        self.assertEqual(yb.state["items"], [item])
        self.assertEqual(yb.state["sources"]["ok"], 1)
        self.assertNotIn("detail", self.data.read_text())
        yb.state = {}
        self.assertEqual(yb.load_state()["items"], [item])

    def test_legacy_error_redacted(self):
        self.data.write_text(json.dumps({"items": [], "sources": {"feed": "err: detail"}}))
        self.assertEqual(yb.load_state()["sources"]["feed"], "err")

    def test_valid_empty_feed_replaces_snapshot(self):
        yb.FETCHERS = [("feed", list)]
        yb.refresh_once()
        self.assertEqual(yb.state["items"], [])
        self.assertEqual(json.loads(self.data.read_text()), yb.state)

    def test_write_failure_does_not_publish_or_stop_scheduler(self):
        yb.FETCHERS = [("feed", list)]
        with patch.object(Path, "replace", side_effect=OSError), \
                patch.object(yb.time, "sleep", side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                yb.refresh()
        self.assertEqual(yb.state, self.old)
        self.assertEqual(json.loads(self.data.read_text()), self.old)


class FeedTests(unittest.TestCase):
    def test_recent_models_sorted_by_instant(self):
        now = datetime(2026, 1, 5, tzinfo=timezone.utc).timestamp()
        models = [{"id": name, "created": now - age, "pricing": {"prompt": 0, "completion": 0}}
                  for name, age in [("older", 86400), ("latest", 0)]]
        with patch.object(yb.time, "time", return_value=now), \
                patch.object(yb, "curl", return_value=json.dumps({"data": models})):
            self.assertTrue(yb.fetch_openrouter()[0]["url"].endswith("/latest"))

    def test_timestamp_round_trip(self):
        data = [{"title": "API", "url": "https://example.org", "created": 1234567890}]
        with patch.object(yb, "curl", return_value=json.dumps(data)):
            published = yb.fetch_v2ex()[0]["published"]
        self.assertEqual(parsedate_to_datetime(published).timestamp(), 1234567890)

    def test_utc_cutoff_in_summer(self):
        now = datetime(2026, 7, 8, tzinfo=timezone.utc).timestamp()
        data = [{"verify_status": "verified", "published": True, "value": "API",
                 "url": "https://example.org", "verified_at": "2026-07-01T00:00:00Z"}]
        with patch.object(yb.time, "time", return_value=now), \
                patch.object(yb, "curl", return_value=json.dumps(data)):
            self.assertEqual(len(yb.fetch_github_tokens()), 1)

    def test_rss_scores_visible_title(self):
        rss = "<rss><item><title>公益&amp;#31449; $100 API</title><link>https://example.org</link></item></rss>"
        with patch.object(yb, "curl", return_value=rss):
            item = yb.fetch_rss("", "feed")[0]
        self.assertEqual(item["score"], yb.score(item["title"]))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = yb.ThreadingHTTPServer(("127.0.0.1", 0), yb.H)
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def post(self, body):
        with closing(HTTPConnection(*self.server.server_address, timeout=3)) as conn:
            conn.request("POST", "/api/analyze", body)
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    def test_invalid_input(self):
        with patch.object(yb, "analyze_with_model", return_value="ok") as model:
            for body, status in [("{", 400), ("[]", 400), ('{"title":42}', 400),
                                 (" " * 8193, 413)]:
                with self.subTest(status=status, length=len(body)):
                    self.assertEqual(self.post(body)[0], status)
            model.assert_not_called()

    def test_model_failure_redacted(self):
        with patch.object(yb, "analyze_with_model", side_effect=OSError("detail")):
            status, body = self.post('{"title":"API"}')
        self.assertEqual(status, 502)
        self.assertNotIn("detail", str(body))

    def test_valid_input(self):
        with patch.object(yb, "analyze_with_model", return_value="ok") as model:
            self.assertEqual(self.post('{"title":" API "}'), (200, {"analysis": "ok"}))
            model.assert_called_once_with("API", "")

    def test_model_disabled(self):
        with patch.object(yb, "LLM_API_KEY", ""):
            self.assertEqual(self.post('{"title":"API"}')[0], 503)
