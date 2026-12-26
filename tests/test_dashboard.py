from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch, Mock

from agentorch import dashboard, quotas, team
from agentorch.demo import Demo
from agentorch.github import GitHubError


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.fake = Demo()
        self.board = team.Team(self.fake, self.fake)

    def test_private_capacity_only(self):
        with patch.object(self.fake, "get", return_value={"private": False}):
            with self.assertRaises(ValueError):
                team.Team(self.fake, self.fake)
            with self.assertRaises(ValueError):
                self.board.change({"action": "status", "status": "busy"})

    def test_initialize_once(self):
        private = Mock()
        private.get.return_value = {"private": True}
        private.login.return_value = "Alice"
        private.paginate.return_value = []
        private.request.return_value = {"body": '{"members":["alice","bob"]}', "number": 99}
        members = ["alice", "Bob"]
        self.assertEqual(team.connect(private, "project/test", members), (["alice", "bob"], 99))
        private.paginate.return_value = [dict(private.request.return_value,
                                              title="AgentOrch capacity for project/test")]
        team.connect(private, "project/test", members)
        private.request.assert_called_once()
        private.login.return_value = "other"
        with self.assertRaises(ValueError):
            team.connect(private, "project/test")

    def test_report_attribution_and_cleanup(self):
        other = self.fake.rows[1]
        self.fake.rows.extend([dict(other, user={"login": "outsider"}),
                               dict(other, body=team.PREFIX + "{")])
        self.board.change(dict(action="status", status="away", service="Grok", used=43, login="jules"))
        people = self.board.snapshot()["people"]
        self.assertEqual(len(people), 4)
        self.assertEqual(people[0]["status"], "away")
        self.assertEqual(people[1]["status"], "busy")
        self.assertFalse(people[0]["meters"]["Grok"]["auto"])
        self.board.change(dict(action="status", status="available", service="Grok", used=None))
        self.assertNotIn("Grok", self.board.snapshot()["people"][0]["meters"])

    def test_first_comment_and_partial_outage(self):
        self.fake.rows.clear()
        published = []
        self.fake.comment = lambda issue, body: published.append((issue, body))
        self.board.sources = ["codex", "go"]
        meter = quotas.reading([quotas.window("Primary", 10)])
        with patch.object(quotas, "collect", return_value=({"Codex": meter}, ["OpenCode Go"])):
            self.board.sync()
        self.assertIn("Codex", published[0][1])
        self.assertEqual(self.board.errors, ["OpenCode Go"])
        with self.assertRaises(ValueError):
            self.board.change(dict(action="status", status="busy", service="Codex", used=100))

    def test_freshness_and_resets(self):
        me = self.board.me
        meter = quotas.reading([quotas.window("Primary", 70), quotas.window("Secondary", 20)])
        reports = {me: {"status": "available", "meters": {"Codex": meter}}}

        def selected():
            return team.rank(team.people_view([me], reports), [])

        self.assertEqual(selected(), me)
        meter["at"] -= team.STALE
        self.assertEqual(selected(), "")
        meter["at"] = int(time.time())
        meter["windows"][0]["reset"] = int(time.time())-1
        self.assertEqual(selected(), "")
        meter["windows"][0] = quotas.window("Primary", 100)
        self.assertEqual(selected(), "")

    def test_assign_and_complete(self):
        recommended = self.board.snapshot()["recommended"]
        self.board.change(dict(action="create", title="new", owner=":auto"))
        item = self.fake.issues[26]
        self.assertEqual(item["assignees"], [{"login": recommended}])
        self.assertNotIn("labels", item)
        self.board.change(dict(action="assign", id=26, previous=[recommended], owner="alex"))
        with self.assertRaises(ValueError):
            self.board.change(dict(action="complete", id=26, previous=[recommended]))
        self.board.change(dict(action="complete", id=26, previous=["alex"]))
        self.assertEqual(item["state"], "closed")

    def test_no_implicit_worker_dispatch_or_approval(self):
        for label in ("agent:running", "agent:queued", "agent:review", "agent:failed", "board", "agent:capacity"):
            self.fake.issues[21]["labels"] = [label]
            for action in ("complete", "assign", "approve"):
                with self.assertRaises(ValueError):
                    self.board.change(dict(action=action, id=21, previous=["alex"], owner="jules"))
        self.assertEqual(self.fake.issues[21]["state"], "open")

    def test_qa_uses_default_branch_and_fixed_workflow(self):
        with patch.object(self.fake, "request") as req:
            self.board.change(dict(action="qa", ref="other"))
            req.assert_called_once_with("POST", "/actions/workflows/agentorch-qa.yml/dispatches", {"ref": "main"})

    def test_missing_workflow(self):
        with patch.object(self.fake, "get", side_effect=[{"private": True}, GitHubError(404, "missing")]):
            view = self.board.snapshot()
            self.assertIn("qa init", view["warning"])
            self.assertTrue(view["tasks"])


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        fake = Demo()
        self.http = dashboard.server(team.Team(fake, fake), 0, True)
        self.host = f"127.0.0.1:{self.http.server_port}"
        self.thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()

    def call(self, path, post=None, **headers):
        conn = http.client.HTTPConnection(self.host, timeout=5)
        try:
            headers = {"X-AgentOrch": "dashboard", "Origin": "http://" + self.host,
                       "Content-Type": "application/json", **headers}
            conn.request("GET" if post is None else "POST", path, json.dumps(post) if post else None, headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_routes(self):
        self.assertIn(b"Team workspace", self.call("/")[1])
        self.assertTrue(json.loads(self.call("/api/state")[1])["demo"])
        self.assertEqual(self.call("/api/change", {"action": "create", "title": "Review"})[0], 200)
        self.assertEqual(self.call("/../config.py")[0], 404)

    def test_reject_cross_origin_and_bad_requests(self):
        data = {"action": "qa"}
        self.assertEqual(self.call("/api/change", data, Origin="https://other.test")[0], 403)
        self.assertEqual(self.call("/api/change", data, Host="other.test")[0], 403)
        self.assertEqual(self.call("/api/change", data, **{"X-AgentOrch": ""})[0], 403)
        self.assertEqual(self.call("/api/change", {"action": "create", "title": ""})[0], 400)
