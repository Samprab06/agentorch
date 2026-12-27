"""GitHub-backed dashboard state and explicit laptop task creation."""
from __future__ import annotations

import json
import threading
import time

from agentorch import labels, quotas, tasks, laptops
from agentorch.config import valid_login
from agentorch.github import GitHubError, NETWORK_ERRORS
from agentorch.qa import WORKFLOW

CAPACITY = "agent:capacity"
PREFIX = "agentorch-usage-v1 "
STALE = 90 * 60


def validate_roster(members):
    if (not isinstance(members, list) or not 1 <= len(members) <= 32
            or not all(valid_login(m) for m in members)
            or len(set(m.lower() for m in members)) != len(members)):
        raise ValueError("Provide unique team GitHub logins")
    return [m.lower() for m in members]


def private(team):
    if team.get("")["private"] is not True:
        raise ValueError("Usage needs a private repository. Specify --team-repo OWNER/PRIVATE.")


def connect(team, project, members=None):
    private(team)
    login = team.login().lower()
    title = "AgentOrch capacity for " + project.lower()
    if members:
        members = validate_roster(members)
        if login not in members:
            raise ValueError("Include your GitHub login in --members")
        team.ensure_label(CAPACITY, "167B66", "Shared team quota reports")
    found = [i for i in team.paginate("/issues", state="open", labels=CAPACITY)
             if "pull_request" not in i and i.get("title") == title]
    if not found and members:
        found = [team.request("POST", "/issues", {
            "title": title, "body": json.dumps({"members": members}), "labels": [CAPACITY]})]
    if len(found) != 1:
        raise ValueError("Expected one open capacity issue. Set it up once with --members LOGIN ...")
    try:
        payload = json.loads(found[0].get("body") or "")
        roster = validate_roster(payload.get("members") if isinstance(payload, dict) else None)
    except ValueError as error:
        raise ValueError("Expected a JSON object containing a members array in the capacity issue") from error
    if members and roster != members:
        raise ValueError("Roster differs. Edit the existing private capacity issue to change members.")
    if login not in roster:
        raise ValueError("Your signed-in GitHub account is absent from the roster")
    return roster, found[0]["number"]


def rank(people, tickets):
    """Prefer available owners with fewest open tasks, then the best remaining window."""
    options = []
    for person in people:
        if person["status"] != "available":
            continue
        remaining = [min(100 - w["used"] for w in meter["windows"])
                     for meter in person["meters"].values() if not meter["stale"]]
        if not remaining or max(remaining) <= 0:
            continue
        count = sum(person["login"] in t["owners"] for t in tickets)
        options.append((count, -max(remaining), person["login"]))
    return min(options)[2] if options else ""


def ticket(item):
    names = tasks.label_names(item)
    state = next((s.split(":")[1] for s in (labels.RUNNING, labels.REVIEW, labels.FAILED,
                  labels.CANCELLED, labels.QUEUED, labels.BLOCKED) if s in names), "")
    if laptops.LABEL in names:
        state = "laptop"
    return {"id": item["number"], "title": item["title"], "worker": state,
            "owners": [a["login"].lower() for a in item.get("assignees", [])]}


def people_view(roster, reports):
    now = time.time()
    result = []
    for login in roster:
        report = reports.get(login, {"status": "unknown", "meters": {}})
        meters = {}
        for service, meter in report["meters"].items():
            expired = any(w["reset"] and w["reset"] <= now for w in meter["windows"])
            meters[service] = dict(meter, stale=bool(expired or now - meter["at"] > STALE))
        worker = report.get("laptop")
        result.append(dict(login=login, status=report["status"], meters=meters,
                           laptop=worker if worker and now-worker["at"] < 120 else None))
    return result


class Team:
    def __init__(self, project, team, members=None, sources=()):
        self.project, self.team = project, team
        self.roster, self.issue = connect(team, project.repository, members)
        self.me = team.login().lower()
        self.sources = sources
        self.errors = []
        self.lock = threading.RLock()
        self.branch = project.get("")["default_branch"]
        self.cached = None

    def reports(self, rows=None):
        reports, ids = {}, {}
        if rows is None:
            rows = self.team.comments(self.issue)
        for row in rows:
            login = ((row.get("user") or {}).get("login") or "").lower()
            body = row.get("body") or ""
            if login not in self.roster or not body.startswith(PREFIX) or len(body) > 12000:
                continue
            try:
                reports[login] = quotas.clean(json.loads(body[len(PREFIX):]))
                ids[login] = row["id"]
            except (ValueError, TypeError, RecursionError):
                continue
        return reports, ids

    def update(self, mutate):
        with self.lock:
            private(self.team)
            reports, ids = self.reports()
            before = reports.get(self.me)
            mine = quotas.clean(before) if before else {"status": "available", "meters": {}}
            mutate(mine)
            if before == mine:
                return
            payload = PREFIX + json.dumps(quotas.clean(mine), separators=(",", ":"))
            if self.me in ids:
                self.team.request("PATCH", f"/issues/comments/{ids[self.me]}", {"body": payload})
            else:
                self.team.comment(self.issue, payload)
            self.cached = None

    def sync(self):
        meters, errors = quotas.collect(self.sources)
        self.errors = errors
        if meters:
            self.update(lambda mine: mine["meters"].update(meters))

    def snapshot(self, force=False):
        with self.lock:
            if not force and self.cached and time.time() - self.cached["at"] < 20:
                return self.cached
            private(self.team)
            rows = self.team.comments(self.issue)
            people = people_view(self.roster, self.reports(rows)[0])
            jobs = laptops.jobs(rows, self.roster)
            tickets = []
            for item in self.project.paginate("/issues", state="open", sort="updated"):
                if not self.eligible(item):
                    continue
                entry = ticket(item)
                tickets.append(entry)
                job = jobs.get(entry["id"])
                if job and entry["worker"] == "laptop":
                    state = job["state"] if laptops.matches(item, job) else "approval changed"
                    entry.update(worker=state, laptop=job["owner"], pr=job.get("pr"))
            qa, warning = [], ""
            try:
                runs = self.project.get(f"/actions/workflows/{WORKFLOW}/runs", per_page=30)
                for row in runs["workflow_runs"]:
                    if row.get("conclusion") == "skipped":
                        continue
                    qa.append(dict(id=row["id"], branch=row["head_branch"], sha=row["head_sha"][:7],
                                   status=row.get("conclusion") or row["status"], at=row["created_at"]))
                    if len(qa) == 8:
                        break
            except GitHubError as error:
                warning = ("Install agentorch qa init on the default branch or check Actions access."
                           if error.status == 404 else "Cannot read Actions. Check GitHub permissions.")
            except NETWORK_ERRORS:
                warning = "Actions unreachable. Try refreshing."
            self.cached = dict(repo=self.project.repository, team=self.team.repository, me=self.me,
                               people=people, tasks=tickets, recommended=rank(people, tickets),
                               qa=qa, warning=warning, at=int(time.time()), demo=False,
                               automatic=[quotas.METERED[s] for s in self.sources], errors=self.errors,
                               services=quotas.SERVICES, branch=self.branch)
            return self.cached

    @staticmethod
    def eligible(item):
        return ("pull_request" not in item and item.get("state") == "open"
                and not {labels.BOARD, CAPACITY}.intersection(tasks.label_names(item)))

    def change(self, data):
        with self.lock:
            self.cached = None
            action = data.get("action")
            if action == "status" and not data.get("service"):
                return self.update(lambda mine: mine.update(status=data.get("status")))
            if action == "status":
                service, used = data.get("service"), data.get("used")
                minutes = data.get("minutes", 0)
                if type(minutes) is not int or not 0 <= minutes <= 525600 or service not in quotas.SERVICES:
                    raise ValueError("Choose a service and valid reset interval")
                if service in [quotas.METERED[s] for s in self.sources]:
                    raise ValueError("Disable this automatic reader before editing it")

                def save(mine):
                    mine["status"] = data.get("status")
                    if used is None:
                        mine["meters"].pop(service, None)
                    else:
                        row = quotas.window("Manual", used, time.time() + minutes * 60 if minutes else None)
                        mine["meters"][service] = quotas.reading([row], False)

                return self.update(save)
            if action == "qa":
                self.project.request("POST", f"/actions/workflows/{WORKFLOW}/dispatches", {"ref": self.branch})
                return
            owner = data.get("owner", "")
            laptop = action == "create" and owner == ":laptop"
            if laptop:
                owner = ""
                private(self.team)
            if owner == ":auto":
                owner = self.snapshot(force=True)["recommended"]
                if not owner:
                    raise ValueError("No fresh capacity. Pick an owner manually.")
            if owner != "" and owner not in self.roster:
                raise ValueError("Choose an owner from the team")
            self.cached = None
            assignment = {"assignees": [owner] if owner else []}
            if action == "create":
                title, body = data.get("title"), data.get("body", "")
                if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 200
                        or not isinstance(body, str) or len(body) > 8000):
                    raise ValueError("Supply a title and up to 8000 characters of details")
                if laptop:
                    self.project.ensure_label(laptops.LABEL, "486BBB", "Approved laptop task")
                    assignment["labels"] = [laptops.LABEL]
                item = self.project.request("POST", "/issues", dict(assignment, title=title.strip(), body=body))
                if laptop:
                    if laptops.LABEL not in tasks.label_names(item):
                        raise ValueError("Issue created without laptop label. Check project write access.")
                    laptops.post(self, item["number"], "queued", digest=tasks.fingerprint(item))
            elif action in ("assign", "complete"):
                number = data.get("id")
                if type(number) is not int or number <= 0:
                    raise ValueError("Choose an issue")
                current = self.project.issue(number)
                if not self.eligible(current) or ticket(current)["worker"]:
                    raise ValueError("Use AgentOrch task controls for worker jobs. Refresh the board.")
                if ticket(current)["owners"] != data.get("previous"):
                    raise ValueError("The owner changed. Refresh before trying again.")
                if action == "complete":
                    self.project.request("PATCH", f"/issues/{number}", {"state": "closed", "state_reason": "completed"})
                    return
                item = self.project.request("PATCH", f"/issues/{number}", assignment)
            else:
                raise ValueError("Unknown action")
            self.cached = None
            if ticket(item)["owners"] != assignment["assignees"]:
                raise ValueError(f"Issue #{item['number']} exists but GitHub declined assignment. Check access.")
