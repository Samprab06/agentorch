"""Private, append-only dispatch receipts for explicitly approved laptop jobs."""
from __future__ import annotations

import json
import re

from agentorch import tasks

PREFIX = "agentorch-laptop-v1 "
LABEL = "agent:laptop"
TRANSITIONS = {
    "queued": ("running",), "running": ("qa", "failed"),
    "qa": ("repair queued", "passed", "failed"),
    "repair queued": ("repairing",), "repairing": ("qa", "failed"),
}


def jobs(rows, roster):
    """First valid successor wins. Ignore edited comments and untrusted identities."""
    result = {}
    for row in sorted(rows, key=lambda x: x["id"]):
        login = ((row.get("user") or {}).get("login") or "").lower()
        text = row.get("body") or ""
        if (login not in roster or not text.startswith(PREFIX) or len(text) > 1500
                or row.get("created_at") != row.get("updated_at")):
            continue
        try:
            data = json.loads(text[len(PREFIX):])
            number, state = data["issue"], data["state"]
            if type(number) is not int or number <= 0:
                continue
            prev = result.get(number)
            if prev is None:
                if state != "queued" or not re.fullmatch("[a-f0-9]{64}", data["digest"]):
                    continue
                job = dict(issue=number, digest=data["digest"], author=login, repairs=0, owner="")
            else:
                if data["parent"] != prev["id"] or state not in TRANSITIONS.get(prev["state"], ()):
                    continue
                job = prev.copy()
                if state in ("running", "repairing"):
                    job.update(owner=login)
                elif prev["owner"] != login:
                    continue
                if state == "qa":
                    if (type(data["pr"]) is not int or data["pr"] <= 0
                            or data["pr"] != job.get("pr", data["pr"])
                            or not re.fullmatch("[a-f0-9]{40}", data["sha"])):
                        continue
                    job.update(pr=data["pr"], sha=data["sha"])
                if state == "repair queued":
                    if job["repairs"] >= 2 or type(data["run"]) is not int or data["run"] <= 0:
                        continue
                    job.update(repairs=job["repairs"]+1, run=data["run"], owner="")
            result[number] = dict(job, state=state, id=row["id"])
        except (TypeError, ValueError, KeyError, RecursionError):
            continue
    return result


def post(board, issue, state, **fields):
    from agentorch.team import private
    private(board.team)
    payload = json.dumps(dict(issue=issue, state=state, **fields))
    row = board.team.comment(board.issue, PREFIX + payload)
    board.cached = None
    return row["id"]


def matches(item, job):
    return (item["state"] == "open" and "pull_request" not in item
            and item["user"]["login"].lower() == job["author"]
            and tasks.fingerprint(item) == job["digest"]
            and {n for n in tasks.label_names(item) if n.startswith("agent:")} == {LABEL})


def route(people):
    """Rank only models their worker offers, using the tightest window per account."""
    options = []
    for person in people:
        worker = person.get("laptop")
        if not worker or worker["busy"] or person["status"] != "available":
            continue
        for name in worker["services"]:
            meter = person["meters"].get(name)
            if not meter or meter["stale"]:
                continue
            remaining = min(100-w["used"] for w in meter["windows"])
            if remaining >= 10:
                options.append((name == "Local", -remaining, person["login"], name))
    return min(options)[2:] if options else None
