"""Install opt-in Playwright checks in the target checkout, never in a worker sandbox."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from agentorch.config import git_root

TEMPLATES = Path(__file__).parent / "templates" / "qa"
WORKFLOW = "agentorch-qa.yml"


def install(root: Path, start: str, url: str, setup: str, ready: str) -> None:
    target = urlsplit(url)
    if (target.scheme != "http" or target.hostname not in ("localhost", "127.0.0.1")
            or target.username is not None or target.password is not None or target.query
            or target.fragment or not target.port or not start.strip() or not ready.strip()):
        raise ValueError("Supply a start command, ready selector and local http://127.0.0.1:PORT URL")
    directory = root / ".agentorch-qa"
    files = {directory / name: (TEMPLATES / name).read_text(encoding="utf-8")
             for name in ("gate.spec.cjs", "playwright.config.cjs", "package.json")}
    files[directory / ".gitignore"] = "node_modules/\nplaywright-report/\ntest-results/\n"
    files[directory / "site.json"] = json.dumps(
        dict(start=start, url=url, setup=setup, ready=ready), indent=2) + "\n"
    files[root / ".github" / "workflows" / WORKFLOW] = (TEMPLATES / WORKFLOW).read_text(encoding="utf-8")
    for path in files:
        if root.resolve() not in path.resolve().parents or path.exists() or path.is_symlink():
            raise ValueError(f"Refusing to overwrite or follow {path}. Edit the installed files directly.")
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as output:
            output.write(content)


def command(args) -> int:
    root = git_root()
    if root is None:
        raise ValueError("Run qa init in the project checkout")
    install(root, args.start, args.url, args.setup, args.ready)
    print("Review .agentorch-qa/site.json and commit .agentorch-qa/ and .github/workflows/" + WORKFLOW)
    print("Add .agentorch-qa/journey.cjs for interaction and recovery tests.")
    return 0


def register(commands) -> None:
    cli = commands.add_parser("qa", help="Install automated browser checks")
    init = cli.add_subparsers(dest="qa_command", required=True).add_parser("init")
    init.add_argument("--url", default="http://127.0.0.1:5173", help="Local page URL including port")
    init.add_argument("--start", default="npm run dev", help="App startup command at repository root")
    init.add_argument("--setup", default="npm ci", help="CI install/build command, or an empty string")
    init.add_argument("--ready", default="body", help="Visible CSS selector when the app is ready")
    init.set_defaults(func=command)
