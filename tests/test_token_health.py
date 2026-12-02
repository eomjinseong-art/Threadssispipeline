import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import token_health as th  # noqa: E402

KST = th.KST


class SisTokenHealthTests(unittest.TestCase):
    def test_threads_warns_under_14_days(self):
        now = dt.datetime(2026, 12, 2, 10, 0, tzinfo=KST)
        exp = int(dt.datetime(2026, 12, 15, 9, 38, tzinfo=KST).timestamp())
        with patch.object(th, "_http_json", return_value=(200, {"data": {"is_valid": True, "expires_at": exp}})):
            msg = th.check_threads("tok", now)
        self.assertIsNotNone(msg)
        self.assertIn("2026-12-15 09:38", msg)

    def test_youtube_ok(self):
        with patch.object(th, "_http_json", return_value=(200, {"access_token": "ya29.abc", "expires_in": 3600})):
            self.assertIsNone(th.check_youtube("id", "sec", "ref"))

    def test_youtube_invalid_grant(self):
        with patch.object(th, "_http_json", return_value=(400, {"error": "invalid_grant", "error_description": "expired"})):
            msg = th.check_youtube("id", "sec", "ref")
        self.assertIn("invalid_grant", msg)
        self.assertNotIn("expired", msg)

    def test_client_from_json_installed(self):
        raw = '{"installed":{"client_id":"abc.apps.googleusercontent.com","client_secret":"s"}}'
        cid, csec = th.client_from_json(raw)
        self.assertEqual(cid, "abc.apps.googleusercontent.com")
        self.assertEqual(csec, "s")


if __name__ == "__main__":
    unittest.main()
