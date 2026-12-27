from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agentorch import banyan, join, laptops
from agentorch.demo import Demo
from agentorch.team import Team
from agentorch.worker import git


class LaptopTests(unittest.TestCase):
    def setUp(self):
        self.fake = Demo()
        self.board = Team(self.fake, self.fake)
        self.worker = join.Worker(self.board, "binary", {"Codex": "test/coder"}, None, threading.Event())
        self.board.change(dict(action="create", owner=":laptop", title="example"))
        self.item = self.fake.issues[26]

    def current(self):
        return laptops.jobs(self.fake.rows, self.board.roster)[26]

    def test_explicit_approval(self):
        job = self.current()
        self.assertTrue(self.worker.valid(job))
        for field, value in [("state", "closed"), ("title", "other"), ("user", {"login": "other"}),
                             ("labels", ["agent:queued"]), ("body", "different")]:
            with patch.dict(self.item, {field: value}):
                self.assertFalse(self.worker.valid(job))
        self.assertEqual(self.board.snapshot()["tasks"][-1]["worker"], "queued")
        self.fake.rows[-1]["user"]["login"] = "outside"
        self.assertFalse(self.worker.valid(job))
        with self.assertRaises(ValueError):
            self.board.change(dict(action="assign", id=26, owner="mina", previous=[]))

    def test_first_claim_wins_and_only_owner_reports(self):
        job = self.current()
        first = self.worker.event(job, "running")
        self.board.team.login = lambda: "mina"
        self.worker.event(job, "running")
        self.assertEqual(self.current()["id"], first)
        self.worker.event(self.current(), "failed")
        self.assertEqual(self.current()["state"], "running")

    def test_only_live_offered_capacity(self):
        self.worker.pulse()
        people = self.board.snapshot()["people"]
        self.assertEqual(laptops.route(people), ("alex", "Codex"))
        people[0]["meters"]["Codex"]["windows"].append({"used": 95})
        self.assertIsNone(laptops.route(people))
        self.worker.busy = True
        self.worker.pulse()
        self.assertIsNone(laptops.route(self.board.snapshot(True)["people"]))
        self.worker.busy = False
        self.worker.pulse()
        with patch("time.time", return_value=time.time()+122):
            self.assertIsNone(laptops.route(self.board.snapshot(True)["people"]))
        self.worker.models = {"Claude": "other"}
        self.worker.pulse()
        self.assertIsNone(laptops.route(self.board.snapshot(True)["people"]))

    def test_interrupted_job_fails_closed(self):
        self.worker.event(self.current(), "running")
        self.worker.tick()
        self.assertEqual(self.current()["state"], "failed")

    def test_success_waits_for_matching_draft(self):
        self.worker.event(self.current(), "running")
        self.worker.event(self.current(), "qa", sha="a"*40, pr=42)
        job = self.current()
        run = dict(id=10, status="completed", conclusion="success", head_sha=job["sha"],
                   head_repository=dict(full_name=self.fake.repository),
                   head_branch=join.branch(26), pull_requests=[dict(number=43)])
        with patch.object(self.worker, "valid", return_value=True), patch.object(
                self.fake, "get", side_effect=lambda path, **kw: {"workflow_runs": [run], "private": True}):
            self.worker.monitor(job)
            self.assertEqual(self.current(), job)
            run["pull_requests"] = [dict(number=42)]
            self.worker.monitor(job)
            self.assertEqual(self.current()["state"], "passed")

    def test_protect_browser_tests_and_workflows(self):
        with tempfile.TemporaryDirectory() as root:
            tree = Path(root)
            git(tree, "init", "-q")
            for name in (".github", ".agentorch-qa", ".env.local"):
                (tree/name).write_text("changed")
                with self.assertRaises(ValueError):
                    join.stage(tree)
                (tree/name).unlink()

    def test_real_git_and_two_repair_limit(self):
        with tempfile.TemporaryDirectory() as root:
            repo = Path(root)
            git(repo, "init", "-q", "-b", "main")
            git(repo, "-c", "user.name=test", "-c", "user.email=t@example.org",
                "commit", "--allow-empty", "-qm", "start")
            self.fake.credentials = Mock()
            self.fake.credentials.token.return_value = "fake"
            original = self.fake.get
            ref = join.branch(26)
            head = lambda: git(repo, "rev-parse", ref)
            source = {"full_name": self.fake.repository}
            runs, prompts = [], []

            def get(path, **kw):
                if path == "/pulls/82":
                    return dict(state="open", draft=True, head=dict(repo=source, sha=head(), ref=ref))
                if path.endswith("/jobs"):
                    return {"jobs": [dict(conclusion="failure", check_run_url="https://example.org/99")]}
                if path.endswith("/annotations"):
                    return [dict(annotation_level="failure", message="phone overflow")]
                if path.endswith("/runs"):
                    return {"workflow_runs": runs}
                return original(path, **kw)

            def clone(tree, *args, **kw):
                if args[0] == "clone":
                    args = (*args[:-2], str(repo), args[-1])
                return git(tree, *args, **kw)

            def mock_run(tree, profile, binary, operation):
                def edit(model, prompt, allowed):
                    self.assertTrue(allowed())
                    prompts.append(prompt)
                    (tree/"app").write_text(str(len(prompts)))
                operation(Mock(edit=edit))

            self.fake.get = get
            request = self.fake.request
            prs = []

            def create(method, path, data):
                if path == "/pulls":
                    prs.append(data)
                    return {"number": 82}
                return request(method, path, data)

            self.fake.request = create
            with patch("agentorch.join.git", clone), patch("agentorch.banyan.run", mock_run):
                self.worker.tick()
                self.assertEqual(self.current()["state"], "qa")
                self.assertTrue(prs[0]["draft"])
                for i in range(3):
                    runs[:] = [dict(id=i+1, head_sha="wrong", head_branch=ref, head_repository=source,
                                    status="completed", conclusion="failure", pull_requests=[dict(number=82)])]
                    self.worker.tick()
                    self.assertEqual(self.current()["state"], "qa")
                    runs[0]["head_sha"] = head()
                    self.worker.tick()
                    self.worker.tick()
                self.assertEqual(self.current()["state"], "failed")
                self.assertEqual(len(prompts), 3)
                self.assertIn("phone overflow", prompts[-1])
                self.assertEqual(len(prs), 1)
                self.assertEqual(git(repo, "show", ref+":app"), "3")
                self.assertEqual(git(repo, "ls-tree", "main"), "")

    def test_external_push_and_ready_pr_stop_repair(self):
        job = dict(pr=4, issue=26, sha="old")
        pr = dict(draft=True, state="open", head=dict(sha="new", ref=join.branch(26),
                                                     repo=dict(full_name=self.fake.repository)))
        with patch.object(self.fake, "get", return_value=pr):
            self.assertFalse(join.check_pr(self.fake, job))
            pr["head"]["sha"] = "old"
            self.assertTrue(join.check_pr(self.fake, job))
            pr["draft"] = False
            self.assertFalse(join.check_pr(self.fake, job))

    def test_mcp_frames_and_receipt(self):
        program = """
import sys, json
for line in sys.stdin:
    m = json.loads(line)
    if 'id' not in m: continue
    print(json.dumps(dict(method="notifications/progress", params={})), flush=True)
    if m['method'] == 'initialize':
        reply = {}
    else:
        p=m['params']
        if p['name']=='banyan_task_start':
            assert p['arguments']['permission']=='edits' and p['arguments']['budget']['max_steps']==40
        else:
            assert p['arguments']['task_id']=='one'
        reply={'structuredContent':dict(task_id='one', status='done')}
    print(json.dumps(dict(id=m['id'], result=reply)), flush=True)
"""
        with subprocess.Popen([sys.executable, "-c", program], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as proc:
            client = banyan.Client(proc)
            client.edit("test/model", "prompt", lambda: True)
            self.assertEqual(client.serial, 4)

    def test_cancel_on_revocation(self):
        client = banyan.Client(None)
        client.connect = Mock()
        client.tool = Mock(return_value={"task_id": "one"})
        with self.assertRaises(RuntimeError):
            client.edit("example/model", "test", Mock(side_effect=[True, False]))
        client.tool.assert_called_with("task_cancel", task_id="one")
