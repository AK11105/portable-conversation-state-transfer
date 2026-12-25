"""`pcst connect <app>`: the exact MCP config for each app, with the full path to this install.

GUI apps such as Claude Desktop don't see your shell's PATH, so the snippet uses absolute paths. By default it is only
printed; --write merges it into the app's config file and keeps a .bak copy of the old file.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

APPS = ("claude-desktop", "claude-code", "cursor", "vscode", "windsurf")


def server_command() -> tuple[str, list[str]]:
    exe = shutil.which("pcst")
    if exe:
        return str(Path(exe).resolve()), ["mcp"]
    return sys.executable, ["-m", "pcst.cli", "mcp"]


def server_entry(db: Optional[str] = None) -> dict[str, Any]:
    cmd, args = server_command()
    entry: dict[str, Any] = {"command": cmd, "args": ([*args[:-1], "--db", str(Path(db).resolve()), args[-1]] if db else args)}
    if os.environ.get("PCST_HOME"):
        entry["env"] = {"PCST_HOME": os.environ["PCST_HOME"]}
    return entry


def config_path(app: str) -> Optional[Path]:
    home = Path.home()
    system = platform.system()
    if app == "claude-desktop":
        if system == "Darwin":
            return home / "Library/Application Support/Claude/claude_desktop_config.json"
        if system == "Windows":
            return Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "Claude/claude_desktop_config.json"
        return home / ".config/Claude/claude_desktop_config.json"
    if app == "cursor":
        return home / ".cursor/mcp.json"
    if app == "windsurf":
        return home / ".codeium/windsurf/mcp_config.json"
    if app == "vscode":
        return Path.cwd() / ".vscode/mcp.json"
    return None


def snippet(app: str, db: Optional[str] = None) -> str:
    entry = server_entry(db)
    if app == "claude-code":
        parts = ["claude", "mcp", "add", "--scope", "user"]
        for k, v in (entry.get("env") or {}).items():
            parts += ["-e", f"{k}={v}"]
        return " ".join([*parts, "pcst", "--", _q(entry["command"]), *map(_q, entry["args"])])
    key = "servers" if app == "vscode" else "mcpServers"
    body = {"type": "stdio", **entry} if app == "vscode" else entry
    return json.dumps({key: {"pcst": body}}, indent=2)


def _q(s: str) -> str:
    return f'"{s}"' if any(c in s for c in " \t") else s


def write(app: str, db: Optional[str] = None) -> Path:
    path = config_path(app)
    if path is None:
        raise ValueError(f"{app} is set up with a command, not a file: run the command that `pcst connect {app}` prints")
    key = "servers" if app == "vscode" else "mcpServers"
    data: dict[str, Any] = {}
    if path.exists():
        raw = path.read_text(encoding="utf-8").strip()
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise ValueError(f"{path} isn't valid JSON ({e}); fix it or add the snippet by hand") from e
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    entry = server_entry(db)
    data.setdefault(key, {})["pcst"] = {"type": "stdio", **entry} if app == "vscode" else entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


AFTER = {
    "claude-desktop": "Quit and reopen Claude Desktop. Then say: \"save this task to pcst as <name>\".",
    "claude-code": "Then in Claude Code: \"save this task to pcst\", or /mcp to check it's connected.",
    "cursor": "Open Cursor Settings > MCP and check that pcst shows as enabled.",
    "vscode": "In VS Code, open Copilot Chat in agent mode; pcst's tools appear in the tools list.",
    "windsurf": "Reload Windsurf's MCP servers from the Cascade panel.",
}
