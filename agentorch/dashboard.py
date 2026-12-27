"""Serve one shared GitHub-backed view from each teammate's loopback address."""
from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentorch import quotas
from agentorch.config import valid_repo
from agentorch.github import GitHub, GitHubError, NETWORK_ERRORS, provider_from_env
from agentorch.team import Team

STATIC = Path(__file__).parent / "templates" / "dashboard"
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/app.css": ("app.css", "text/css")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_data(self, status, value, mime="application/json"):
        content = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(content)

    def handle_api(self, post=False):
        host = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self.send_data(403, {"error": "Local access only"})
        if not post and self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            return self.send_data(200, (STATIC / filename).read_bytes(), mime)
        if self.headers.get("X-AgentOrch") != "dashboard":
            return self.send_data(403, {"error": "Use the dashboard"})
        team = self.server.team
        try:
            if post and self.path == "/api/change":
                if (self.headers.get("Origin") != "http://" + host
                        or self.headers.get_content_type() != "application/json"):
                    return self.send_data(403, {"error": "Bad request origin or type"})
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 40000:
                    return self.send_data(413, {"error": "Invalid request size"})
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object")
                team.change(payload)
                return self.send_data(200, {"ok": True})
            if not post and self.path in ("/api/state", "/api/refresh"):
                state = team.snapshot(force=self.path == "/api/refresh")
                return self.send_data(200, dict(state, demo=self.server.demo, syncError=self.server.sync_error))
        except GitHubError as error:
            return self.send_data(502, {"error": f"GitHub HTTP {error.status}. Check permissions and refresh."})
        except NETWORK_ERRORS + (OSError,):
            return self.send_data(502, {"error": "GitHub unreachable. Check the board before retrying."})
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            return self.send_data(400, {"error": str(exc) if type(exc) is ValueError else "Invalid request"})
        return self.send_data(404, {"error": "Not found"})

    def do_GET(self):
        self.handle_api()

    def do_POST(self):
        self.handle_api(True)


def server(team, port, demo=False):
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.team, http.demo, http.sync_error = team, demo, False
    return http


def poll_usage(http, done):
    while not done.is_set():
        try:
            http.team.sync()
            http.sync_error = False
        except Exception:
            http.sync_error = True
        done.wait(300)


def connect(args):
    if args.demo:
        from agentorch.demo import Demo
        fake = Demo()
        team = Team(fake, fake)
    else:
        from agentorch.cli import target_repo
        repo = target_repo(args, None)
        private_repo = args.team_repo or repo
        if not valid_repo(private_repo):
            raise ValueError("Expected OWNER/REPO for --team-repo")
        if args.sync and not (args.repo or args.team_repo):
            raise ValueError("Give an explicit --repo or --team-repo before publishing automatic readings")
        auth = provider_from_env()
        team = Team(GitHub(repo, auth), GitHub(private_repo, auth), args.members, args.sync)
    return team


def command(args):
    return serve(args, connect(args))


def serve(args, team, worker=None):
    if not 0 <= args.port <= 65535:
        raise ValueError("Invalid port")
    done = worker.done if worker else threading.Event()
    with server(team, args.port, args.demo) as http:
        url = f"http://127.0.0.1:{http.server_port}"
        print(f"{'Offline demo' if args.demo else team.project.repository} | {url}", flush=True)
        if worker:
            thread = threading.Thread(target=worker.loop, daemon=True)
            thread.start()
        elif team.sources:
            print(f"Syncing usage to {team.team.repository} issue #{team.issue} as {team.me}", flush=True)
            threading.Thread(target=poll_usage, args=(http, done), daemon=True).start()
        if args.open:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            done.set()
            if worker:
                thread.join()
    return 0


def options(ui):
    ui.add_argument("--repo", help="Target GitHub repository OWNER/REPO")
    ui.add_argument("--team-repo", help="Private GitHub repository for capacity reports (defaults to --repo)")
    ui.add_argument("--members", nargs="+", help="Initialize capacity issue with these GitHub logins once")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--sync", choices=list(quotas.METERED), nargs="+", default=[])
    ui.add_argument("--open", action="store_true", help="Open the browser on launch")


def register(commands):
    from agentorch import join
    laptop = commands.add_parser("join", help="Serve the dashboard and run approved BanyanCode jobs")
    options(laptop)
    laptop.add_argument("--model", action="append", default=[], help="Service=provider/model, omit to list")
    laptop.add_argument("--banyancode", default="banyancode")
    laptop.set_defaults(func=join.command, demo=False)
    ui = commands.add_parser("dashboard", help="Open the shared tasks, usage and QA dashboard")
    options(ui)
    ui.add_argument("--demo", action="store_true", help="Local sample data, no credentials or GitHub calls")
    ui.set_defaults(func=command)
    status = commands.add_parser("claude-status", help="Read sanitized quota counters from Claude Code statusLine")
    status.set_defaults(func=quotas.claude_status)
