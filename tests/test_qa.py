import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentorch.cli import main
from agentorch.qa import install, WORKFLOW


class QaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_install_and_preserve(self):
        with patch("agentorch.qa.git_root", return_value=self.root):
            self.assertEqual(main(["qa", "init", "--start", "npm start", "--ready", "#app"]), 0)
        out = self.root / ".agentorch-qa"
        self.assertEqual(json.loads((out / "site.json").read_text())["ready"], "#app")
        workflow = (self.root / ".github/workflows" / WORKFLOW).read_text()
        self.assertIn("pull_request:", workflow)
        self.assertNotIn("pull_request_target", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("contents: read", workflow)
        (out / "gate.spec.cjs").write_text("custom")
        with self.assertRaises(ValueError):
            install(self.root, "start", "http://localhost:3000", "", "main")
        self.assertEqual((out / "gate.spec.cjs").read_text(), "custom")

    def test_local_only(self):
        for url in ("https://example.org:1234", "http://localhost", "http://user:pw@localhost:80"):
            with self.assertRaises(ValueError):
                install(self.root, "start", url, "", "body")
        self.assertFalse(list(self.root.iterdir()))
