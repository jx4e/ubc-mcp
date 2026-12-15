"""Where is ubc-mcp installed, and how do we make it available everywhere?

Claude Code keeps MCP servers in ~/.claude.json, either at the top level
(user scope, every project) or under projects[<folder>] (project scope).
It can also come as a Claude Code plugin, which is available in every
project like user scope but lives elsewhere: Claude Code lists enabled
plugins in ~/.claude/settings.json as enabledPlugins["<plugin>@<marketplace>"].
Claude Desktop has its own config with a top-level mcpServers. Detection is
read-only and never raises: a file we can't read or understand reports
"unknown" for that row instead of breaking the status page.

~/.claude.json also holds a lot of unrelated Claude Code state, so the one
write we do (enable_user_scope) is atomic, keeps a backup, and refuses if
Claude Code touched the file while we were working.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import ubc_mcp

BACKUP_NAME = ".claude.json.ubc-mcp.bak"
PLUGIN_NAME = "ubc-mcp"


@dataclass(frozen=True)
class Installs:
    desktop: Literal["yes", "no", "unknown"]
    code: Literal["user", "plugin", "project", "no", "unknown"]
    code_projects: tuple[str, ...] = ()


class ConfigChanged(Exception):
    """The config file changed between our read and our write."""


def desktop_config_path(
    platform: str = sys.platform,
    home: Path | None = None,
    env: Mapping[str, str] = os.environ,
) -> Path:
    home = home or Path.home()
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if platform == "win32":
        appdata = env.get("APPDATA") or str(home / "AppData" / "Roaming")
        return Path(appdata) / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def is_ubc_entry(name: str, entry: object) -> bool:
    if name == "ubc":
        return True
    if not isinstance(entry, dict):
        return False
    args = entry.get("args")
    parts = [str(entry.get("command", ""))]
    if isinstance(args, list):
        parts += [str(a) for a in args]
    return "ubc-mcp" in " ".join(parts)


def _has_ubc(servers: object) -> bool:
    """True/False for a mcpServers dict; raises ValueError if it isn't one."""
    if servers is None:
        return False
    if not isinstance(servers, dict):
        raise ValueError("mcpServers is not an object")
    return any(is_ubc_entry(str(n), e) for n, e in servers.items())


def _load(path: Path) -> dict | None:
    """Parsed top-level object; None if the file is missing; ValueError if bad."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(str(e)) from e
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise ValueError("invalid JSON") from e
    if not isinstance(data, dict):
        raise ValueError("top level is not an object")
    return data


def _detect_desktop(path: Path) -> Literal["yes", "no", "unknown"]:
    try:
        data = _load(path)
        if data is None:
            return "no"
        return "yes" if _has_ubc(data.get("mcpServers")) else "no"
    except ValueError:
        return "unknown"


def _detect_code(path: Path) -> tuple[Literal["user", "project", "no", "unknown"], tuple[str, ...]]:
    try:
        data = _load(path)
        if data is None:
            return "no", ()
        user = _has_ubc(data.get("mcpServers"))
        projects = data.get("projects")
        if projects is not None and not isinstance(projects, dict):
            raise ValueError("projects is not an object")
        found: list[str] = []
        for folder, proj in (projects or {}).items():
            if not isinstance(proj, dict):
                raise ValueError("project entry is not an object")
            if _has_ubc(proj.get("mcpServers")):
                found.append(str(folder))
    except ValueError:
        return "unknown", ()
    if user:
        return "user", tuple(found)
    if found:
        return "project", tuple(found)
    return "no", ()


def claude_settings_path(claude_json: Path) -> Path:
    """~/.claude/settings.json, beside ~/.claude.json."""
    return claude_json.parent / ".claude" / "settings.json"


def _plugin_enabled(settings: Path) -> bool:
    """True if Claude Code has the ubc-mcp plugin enabled; never raises."""
    try:
        data = _load(settings)
    except ValueError:
        return False
    plugins = (data or {}).get("enabledPlugins")
    if not isinstance(plugins, dict):
        return False
    return any(
        str(key).split("@", 1)[0] == PLUGIN_NAME and value is True
        for key, value in plugins.items()
    )


def detect_installs(claude_json: Path, desktop_json: Path) -> Installs:
    code, projects = _detect_code(claude_json)
    # A plugin covers every project, so it outranks project scope and an
    # unreadable ~/.claude.json; a user-scope entry says the same thing.
    if code != "user" and _plugin_enabled(claude_settings_path(claude_json)):
        code = "plugin"
    return Installs(desktop=_detect_desktop(desktop_json), code=code, code_projects=projects)


def _repo_root() -> Path | None:
    for parent in Path(ubc_mcp.__file__).resolve().parents:
        try:
            meta = tomllib.loads((parent / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("project", {}).get("name") == "ubc-mcp":
            return parent
    return None


def this_server_entry() -> dict:
    root = _repo_root()
    if root is None:
        return {"command": sys.executable, "args": ["-m", "ubc_mcp.server"]}
    return {
        "type": "stdio",
        "command": "uv",
        "args": ["--directory", str(root), "run", "ubc-mcp"],
        "env": {},
    }


def _before_replace(path: Path, stat: os.stat_result) -> None:
    """Refuse to replace a file that changed since we read it."""
    now = path.stat()
    if now.st_mtime_ns != stat.st_mtime_ns or now.st_size != stat.st_size:
        raise ConfigChanged(f"{path} changed while we were editing it")


def enable_user_scope(claude_json: Path, entry: dict) -> None:
    stat = claude_json.stat()
    raw = claude_json.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{claude_json} is not a JSON object")
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = data["mcpServers"] = {}
    servers["ubc"] = entry

    backup = claude_json.with_name(BACKUP_NAME)
    shutil.copy2(claude_json, backup)

    fd, tmp_name = tempfile.mkstemp(dir=claude_json.parent, prefix=".claude.json.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            # Claude Code writes no trailing newline, and keeps non-ASCII as is.
            json.dump(data, f, indent=2, ensure_ascii=False)
        shutil.copymode(claude_json, tmp)
        _before_replace(claude_json, stat)
        os.replace(tmp, claude_json)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
