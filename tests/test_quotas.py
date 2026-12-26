import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from agentorch import quotas as q


class MeterTests(unittest.TestCase):
    def test_filters_payload_and_rejects_percent(self):
        data = {"status": "busy", "token": "secret", "meters": {
            "Claude": q.reading([q.window("5h", 18)])}}
        data["meters"]["Claude"]["secret"] = "secret"
        self.assertNotIn("secret", str(q.clean(data)))
        for v in (101, -1, float("nan"), True, "123"):
            with self.assertRaises(ValueError):
                q.window("5h", v)

    def test_statusline_scrubs_and_keeps_reading_date(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(q, "state_home", return_value=Path(tmp)):
            payload = {"transcript_path": "private", "rate_limits": {"seven_day": {
                "used_percentage": 40, "resets_at": 1900000000}}}
            with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                self.assertEqual(q.claude_status(None), 0)
            self.assertNotIn("private", (Path(tmp) / "claude-usage.json").read_text())
            self.assertEqual(q.claude()["windows"], [q.window("7d", 40, 1900000000)])

    def test_codex_only_reads(self):
        proc = MagicMock()
        proc.stdout = iter([json.dumps({"id": 1, "result": {}}), '{"method":"notification"}',
                            json.dumps({"id": 2, "result": {"rateLimits": {"primary": {"usedPercent": 7}}}})])
        with patch.object(q.subprocess, "Popen") as popen:
            popen.return_value.__enter__.return_value = proc
            self.assertEqual(q.codex()["windows"][0]["used"], 7)
        self.assertEqual([json.loads(c.args[0])["method"] for c in proc.stdin.write.call_args_list],
                         ["initialize", "initialized", "account/rateLimits/read"])

    def test_go(self):
        usage = {k: {"percent": 80, "status": "ok", "resetsAt": "2027-01-17T12:00:00Z"}
                 for k in ("rolling", "weekly", "monthly")}
        usage["weekly"]["status"] = "rate-limited"
        with patch.dict(os.environ, {"OPENCODE_GO_API_KEY": "secret"}), patch.object(q, "urlopen") as get:
            get.return_value = io.BytesIO(json.dumps({"usage": usage}).encode())
            meter = q.go()
            self.assertNotIn("secret", str(meter))
            self.assertEqual([w["used"] for w in meter["windows"]], [80, 100, 80])
            self.assertFalse(get.call_args.args[0].headers)
        with patch.object(q, "go", side_effect=ValueError("secret")):
            self.assertEqual(q.collect(["go"]), ({}, ["OpenCode Go"]))
