"""One bounded BanyanCode task over newline-delimited MCP stdio."""
from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import time

from agentorch.sandbox import Runner


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.buffer = b""
        self.serial = 0

    def send(self, **data):
        self.proc.stdin.write((json.dumps(dict(jsonrpc="2.0", **data)) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method, params, timeout=60):
        self.serial += 1
        self.send(id=self.serial, method=method, params=params)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if b"\n" not in self.buffer:
                if not select.select([self.proc.stdout], [], [], max(0, deadline-time.monotonic()))[0]:
                    break
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk or len(self.buffer) > 4000000:
                    raise RuntimeError("MCP stream closed or oversized")
                self.buffer += chunk
                continue
            line, self.buffer = self.buffer.split(b"\n", 1)
            msg = json.loads(line)
            if "method" in msg:
                if "id" in msg:
                    reply = ({"result": {}} if msg["method"] == "ping" else
                             {"error": {"code": -32601, "message": "unsupported"}})
                    self.send(id=msg["id"], **reply)
                continue
            if msg.get("id") == self.serial:
                if "error" in msg:
                    raise RuntimeError("MCP request rejected")
                return msg["result"]
        raise TimeoutError("MCP timed out")

    def connect(self):
        self.call("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                     clientInfo=dict(name="agentorch", version="1")))
        self.send(method="notifications/initialized", params={})

    def tool(self, name, **args):
        reply = self.call("tools/call", dict(name="banyan_" + name, arguments=args),
                          5 if name == "task_cancel" else 60)
        if reply.get("isError"):
            raise RuntimeError("BanyanCode rejected " + name)
        return reply["structuredContent"]

    def edit(self, model, prompt, allowed):
        self.connect()
        if not allowed():
            raise RuntimeError("Approval withdrawn")
        start = self.tool("task_start", agent="coder", model=model, prompt=prompt, worktree="shared",
                          permission="edits", max_subagents=0, budget=dict(max_steps=40, timeout_s=900))
        handle = start["task_id"]
        deadline = time.monotonic() + 915
        try:
            while time.monotonic() < deadline and allowed():
                state = self.tool("task_status", task_id=handle, wait_seconds=10)
                if state["status"] == "done":
                    result = self.tool("task_result", task_id=handle)
                    if (result["status"] != "done" or result.get("done_with_failures")
                            or result.get("reported_failures") or state.get("done_with_failures")):
                        raise RuntimeError("Unresolved tool failures")
                    return
                if state["status"] not in ("running", "queued"):
                    raise RuntimeError("Task blocked or failed")
                time.sleep(1)
            raise RuntimeError("Task expired or cancelled")
        except BaseException:
            self.tool("task_cancel", task_id=handle)
            raise


def run(tree, profile, binary, operation):
    # Only expose the native executable, never the user's entire bin directory.
    install = tree.parent / "bin"
    install.mkdir()
    exe = install / "banyancode"
    shutil.copyfile(binary, exe)
    exe.chmod(0o755)
    argv = [str(exe), "mcp", "serve", "--cwd", str(tree), "--permission", "edits",
            "--tools", "task", "--max-tasks", "1", "--no-rehydrate"]
    env = dict(HOME=str(profile), PATH=f"{install}:/usr/bin:/bin", LANG="C.UTF-8",
               XDG_DATA_HOME=str(profile / ".local/share"), XDG_CONFIG_HOME=str(profile / ".config"),
               XDG_STATE_HOME="/tmp/state", XDG_CACHE_HOME="/tmp/cache", BANYANCODE_TELEMETRY="off", CI="1")
    command = Runner()._bwrap(argv, tree, profile, [tree / ".git"], env, True, {})
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={"PATH": os.defpath}) as proc:
        try:
            return operation(Client(proc))
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
