"""An offline, in-memory GitHub stand-in for the dashboard walkthrough."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from agentorch import quotas
from agentorch.team import PREFIX


class Demo:
    repository = "studio/field-notes"
    roster = ["alex", "jules", "mina", "noor"]

    def __init__(self):
        self.rows = []
        self.issues = {}
        self.runs = []
        now = int(time.time())
        for i, (person, pairs) in enumerate(zip(self.roster, (
                [("Codex", 24), ("Kiro", 53)], [("Claude", 84), ("OpenCode Go", 37)],
                [("Codex", 51), ("Gemini EDU", 15)], [("Kiro", 100), ("Copilot", 69)]))):
            meters = {}
            for name, percent in pairs:
                auto = name in quotas.METERED.values()
                meters[name] = quotas.reading([quotas.window("5h" if auto else "Manual", percent,
                                                             now + 3600 * (i + 1))], auto)
            body = PREFIX + json.dumps(dict(status="busy" if i == 1 else "available", meters=meters))
            self.rows.append({"id": i, "user": {"login": person}, "body": body})
        for owner, title in [
            ("alex", "Connect the sensor stream"), ("jules", "Handle missing timestamps"),
            ("mina", "Polish the mobile layout"), ("noor", "Check offline recovery"),
            ("", "Review chart labels and units")]:
            self.request("POST", "/issues", {"title": title, "assignees": [owner] if owner else []})
        for i, (branch, status) in enumerate([("main", "success"), ("ui/mobile", "failure"),
                                               ("data/replay", "in_progress")]):
            self.run(branch, status, now - (2 - i) * 630)

    def run(self, branch, status, at):
        self.runs.insert(0, {"id": len(self.runs)+1, "head_branch": branch, "head_sha": "b012ed" + str(len(self.runs)),
                             "status": status, "created_at": datetime.fromtimestamp(at, timezone.utc).isoformat()})

    def login(self):
        return self.roster[0]

    def get(self, path, **kw):
        if not path:
            return {"private": True, "default_branch": "main"}
        for run in self.runs:
            if run["status"] == "queued" and time.time() - datetime.fromisoformat(run["created_at"]).timestamp() > 4:
                run["status"] = "success"
        return {"workflow_runs": self.runs}

    def comments(self, number):
        return self.rows

    def paginate(self, path, **kw):
        if kw.get("labels"):
            return [{"number": 1, "title": "AgentOrch capacity for " + self.repository,
                     "body": json.dumps({"members": self.roster})}]
        return list(self.issues.values())

    def issue(self, number):
        return self.issues[number]

    def ensure_label(self, *args):
        pass

    def comment(self, number, body):
        row = dict(id=len(self.rows)+10, user={"login": self.login()}, body=body)
        self.rows.append(row)
        return row

    def request(self, method, path, data):
        data = dict(data)
        if path.startswith("/issues/comments/"):
            self.rows[int(path.split("/")[-1])].update(data)
            return
        if path.endswith("/dispatches"):
            self.run("main", "queued", time.time())
            return
        number = 21 + len(self.issues) if method == "POST" else int(path.split("/")[-1])
        item = self.issues.setdefault(number, {"number": number, "state": "open", "user": {"login": self.login()}})
        if "assignees" in data:
            data["assignees"] = [{"login": owner} for owner in data["assignees"]]
        item.update(data)
        return item
