"""Local, opt-in usage readers. Only normalized counters leave this module."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

from agentorch.config import state_home

SERVICES = ("Codex", "Claude", "OpenCode Go", "Gemini EDU", "Kiro", "Copilot", "Grok", "Purdue", "OpenCode Free", "Local")
WINDOWS = ("Primary", "Secondary", "5h", "7d", "Month", "Manual")
METERED = {"codex": "Codex", "claude": "Claude", "go": "OpenCode Go"}


def window(label, used, reset=None):
    if label not in WINDOWS or type(used) not in (int, float) or not 0 <= used <= 100:
        raise ValueError("Invalid quota percentage")
    if reset is not None and (type(reset) not in (int, float) or not 0 < reset < 10**11):
        raise ValueError("Invalid reset time")
    return {"name": label, "used": round(used, 1), "reset": int(reset) if reset else None}


def clean(data):
    """Validate untrusted issue data and strip unknown fields before any re-publication."""
    if not isinstance(data, dict) or data.get("status") not in ("available", "busy", "away"):
        raise ValueError("Invalid availability")
    report = {"status": data["status"], "meters": {}}
    if not isinstance(data.get("meters"), dict):
        raise ValueError("Invalid report")
    for name, meter in data["meters"].items():
        if name not in SERVICES or not isinstance(meter, dict):
            raise ValueError("Unknown provider")
        stamp = meter.get("at")
        rows = meter.get("windows")
        if type(stamp) is not int or not 0 < stamp <= time.time() + 120:
            raise ValueError("Invalid reading time")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3 or not all(isinstance(r, dict) for r in rows):
            raise ValueError("Invalid windows")
        report["meters"][name] = {"at": stamp, "auto": meter.get("auto") is True,
                                  "windows": [window(r.get("name"), r.get("used"), r.get("reset")) for r in rows]}
    worker = data.get("laptop")
    if isinstance(worker, dict) and type(worker.get("at")) is int and 0 < worker["at"] <= time.time()+60:
        services = worker.get("services")
        if isinstance(services, list) and all(s in SERVICES for s in services):
            report["laptop"] = dict(at=worker["at"], busy=worker.get("busy") is True, services=services)
    return report


def reading(rows, auto=True):
    if not rows:
        raise ValueError("No usage reported")
    return {"at": int(time.time()), "auto": auto, "windows": rows}


def go():
    token = os.environ.get("OPENCODE_GO_API_KEY")
    if not token:
        raise ValueError("Set OPENCODE_GO_API_KEY locally")
    request = Request("https://opencode.ai/inference/go/v1/usage")
    request.add_unredirected_header("Authorization", "Bearer " + token)
    with urlopen(request, timeout=12) as response:
        data = json.load(response)["usage"]
    rows = []
    for key, label in (("rolling", "5h"), ("weekly", "7d"), ("monthly", "Month")):
        item = data[key]
        reset = datetime.fromisoformat(item["resetsAt"].replace("Z", "+00:00")).timestamp()
        used = 100 if item["status"] == "rate-limited" else item["percent"]
        rows.append(window(label, used, reset))
    return reading(rows)


def codex():
    # The signed-in CLI supplies the account limit snapshot. No turn or thread is started.
    with subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=Path.home()) as proc:
        timer = threading.Timer(18, proc.kill)
        timer.start()
        try:
            def rpc(method, ident=None, params=None):
                msg = {"method": method, "params": params or {}}
                if ident is not None:
                    msg["id"] = ident
                proc.stdin.write(json.dumps(msg) + "\n")
                proc.stdin.flush()
                if ident is not None:
                    for line in proc.stdout:
                        reply = json.loads(line)
                        if reply.get("id") == ident and "method" not in reply:
                            return reply["result"]
                    raise ValueError("No response from Codex")

            rpc("initialize", 1, {"clientInfo": {"name": "agentorch", "version": "1.0"}})
            rpc("initialized")
            limits = rpc("account/rateLimits/read", 2)["rateLimits"]
            return reading([window(key.title(), limits[key]["usedPercent"], limits[key].get("resetsAt"))
                            for key in ("primary", "secondary") if limits.get(key)])
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def claude_status(args):
    """Claude Code statusLine adapter. Discard everything except the two usage windows."""
    try:
        rates = json.load(sys.stdin).get("rate_limits") or {}
        rows = [window(label, rates[key]["used_percentage"], rates[key].get("resets_at"))
                for key, label in (("five_hour", "5h"), ("seven_day", "7d")) if rates.get(key)]
        if not rows:
            return 0
        directory = state_home()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as fh:
            json.dump(reading(rows), fh)
        os.replace(fh.name, directory / "claude-usage.json")
        print("Claude " + " | ".join(f"{r['name']} {r['used']}% used" for r in rows))
    except (TypeError, ValueError, KeyError, AttributeError, OSError):
        return 1
    return 0


def claude():
    data = json.loads((state_home() / "claude-usage.json").read_text(encoding="utf-8"))
    return clean({"status": "available", "meters": {"Claude": data}})["meters"]["Claude"]


def collect(sources):
    meters, errors = {}, []
    for key in sources:
        name = METERED[key]
        try:
            meters[name] = {"go": go, "codex": codex, "claude": claude}[key]()
        except Exception as exc:
            # Provider errors can contain raw request information. Never log their text.
            logging.debug("%s usage unavailable (%s)", name, type(exc).__name__)
            errors.append(name)
    return meters, errors
