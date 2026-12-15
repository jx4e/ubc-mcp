import json
import os
import types
from pathlib import Path

import pytest

from ubc_mcp.status import installs
from ubc_mcp.status.installs import (
    ConfigChanged,
    desktop_config_path,
    detect_installs,
    enable_user_scope,
    this_server_entry,
)

ENTRY = {"type": "stdio", "command": "uv", "args": ["run", "ubc-mcp"], "env": {}}


def _write(path: Path, data) -> Path:
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path


def _detect(tmp_path, claude=None, desktop=None):
    c, d = tmp_path / "claude.json", tmp_path / "desktop.json"
    if claude is not None:
        _write(c, claude)
    if desktop is not None:
        _write(d, desktop)
    return detect_installs(c, d)


def test_user_scope_detected(tmp_path):
    r = _detect(tmp_path, {"mcpServers": {"ubc": ENTRY}})
    assert r.code == "user"


def test_project_scope_lists_folders(tmp_path):
    r = _detect(tmp_path, {"projects": {
        "/a": {"mcpServers": {"ubc": ENTRY}},
        "/b": {"mcpServers": {"ubc": ENTRY}},
        "/c": {"mcpServers": {}},
    }})
    assert r.code == "project"
    assert r.code_projects == ("/a", "/b")


def test_entry_under_another_name_is_detected(tmp_path):
    r = _detect(tmp_path, {"mcpServers": {"uni": {"command": "uv", "args": ["run", "ubc-mcp"]}}})
    assert r.code == "user"


def test_desktop_detected(tmp_path):
    r = _detect(tmp_path, desktop={"mcpServers": {"ubc": ENTRY}})
    assert r.desktop == "yes"


def test_missing_files_mean_no(tmp_path):
    r = _detect(tmp_path)
    assert r.desktop == "no" and r.code == "no"


def test_malformed_json_means_unknown(tmp_path):
    r = _detect(tmp_path, "{not json", "{not json")
    assert r.desktop == "unknown" and r.code == "unknown"


def test_non_dict_shapes_mean_unknown_not_crash(tmp_path):
    assert _detect(tmp_path, [], []).code == "unknown"
    r = _detect(tmp_path, {"projects": "x"})
    assert r.code == "unknown"


def test_desktop_config_path_per_platform(tmp_path):
    assert desktop_config_path("darwin", tmp_path, {}) == (
        tmp_path / "Library/Application Support/Claude/claude_desktop_config.json"
    )
    assert desktop_config_path("win32", tmp_path, {"APPDATA": str(tmp_path / "AD")}) == (
        tmp_path / "AD" / "Claude" / "claude_desktop_config.json"
    )
    assert desktop_config_path("linux", tmp_path, {}) == (
        tmp_path / ".config/Claude/claude_desktop_config.json"
    )


def test_this_server_entry_points_at_repo():
    e = this_server_entry()
    assert e["command"] == "uv" and e["args"][-2:] == ["run", "ubc-mcp"]
    assert (Path(e["args"][1]) / "pyproject.toml").exists()


def test_enable_user_scope_writes_backup_and_keeps_projects(tmp_path):
    p = tmp_path / ".claude.json"
    original = {"numStartups": 3, "projects": {"/a": {"mcpServers": {"ubc": ENTRY}}}}
    _write(p, json.dumps(original, indent=2))
    before = p.read_bytes()
    enable_user_scope(p, ENTRY)
    data = json.loads(p.read_text())
    assert data["mcpServers"]["ubc"] == ENTRY
    assert data["projects"] == original["projects"] and data["numStartups"] == 3
    assert (tmp_path / ".claude.json.ubc-mcp.bak").read_bytes() == before


def test_enable_user_scope_refuses_when_file_changed(tmp_path, monkeypatch):
    p = tmp_path / ".claude.json"
    _write(p, {"a": 1})
    before = p.read_bytes()

    def touch(path, stat):
        path.write_text('{"a": 1, "b": 2}')
        os.utime(path, ns=(stat.st_mtime_ns + 10**9, stat.st_mtime_ns + 10**9))
        real(path, stat)

    real = installs._before_replace
    monkeypatch.setattr(installs, "_before_replace", touch)
    with pytest.raises(ConfigChanged):
        enable_user_scope(p, ENTRY)
    assert p.read_text() == '{"a": 1, "b": 2}' and before != p.read_bytes()
    assert not list(tmp_path.glob("*.tmp*"))


def test_deeply_nested_json_means_unknown(tmp_path):
    r = _detect(tmp_path, "[" * 100000, "[" * 100000)
    assert r.desktop == "unknown" and r.code == "unknown"


def test_enable_user_scope_preserves_mode(tmp_path):
    p = tmp_path / ".claude.json"
    _write(p, {"a": 1})
    p.chmod(0o600)
    enable_user_scope(p, ENTRY)
    assert p.stat().st_mode & 0o777 == 0o600


def test_repo_root_requires_ubc_mcp_pyproject(tmp_path, monkeypatch):
    other = tmp_path / "other"
    (other / "src" / "pkg").mkdir(parents=True)
    (other / "pyproject.toml").write_text('[project]\nname = "someone-else"\n')
    fake = types.SimpleNamespace(__file__=str(other / "src" / "pkg" / "__init__.py"))
    monkeypatch.setattr(installs, "ubc_mcp", fake)
    assert installs._repo_root() is None
    assert this_server_entry()["args"] == ["-m", "ubc_mcp.server"]
    (other / "pyproject.toml").write_text('[project]\nname = "ubc-mcp"\n')
    assert installs._repo_root() == other.resolve()


def test_enable_user_scope_keeps_non_ascii_as_utf8(tmp_path):
    p = tmp_path / ".claude.json"
    p.write_bytes(json.dumps({"projects": {"/Users/José/课程": {}}}, ensure_ascii=False).encode("utf-8"))
    enable_user_scope(p, {**ENTRY, "env": {"NOTE": "café ☕"}})
    raw = p.read_bytes()
    assert "/Users/José/课程".encode("utf-8") in raw
    assert "café ☕".encode("utf-8") in raw
    assert b"\\u" not in raw
    assert json.loads(raw.decode("utf-8"))["mcpServers"]["ubc"]["env"]["NOTE"] == "café ☕"


# --- Claude Code plugin ---


def _settings(tmp_path, data):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    return _write(path, data)


def test_enabled_plugin_counts_as_everywhere(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp@ubc-mcp": True}})
    assert _detect(tmp_path).code == "plugin"


def test_plugin_from_another_marketplace_name_is_detected(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp@jx4e": True}})
    assert _detect(tmp_path).code == "plugin"


def test_disabled_plugin_is_not_an_install(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp@ubc-mcp": False}})
    assert _detect(tmp_path).code == "no"


def test_plugin_with_a_similar_name_is_not_ours(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp-extra@x": True}})
    assert _detect(tmp_path).code == "no"


def test_plugin_outranks_project_scope(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp@ubc-mcp": True}})
    r = _detect(tmp_path, {"projects": {"/a": {"mcpServers": {"ubc": ENTRY}}}})
    assert r.code == "plugin"


def test_user_scope_outranks_plugin(tmp_path):
    _settings(tmp_path, {"enabledPlugins": {"ubc-mcp@ubc-mcp": True}})
    assert _detect(tmp_path, {"mcpServers": {"ubc": ENTRY}}).code == "user"


def test_unreadable_settings_mean_no_plugin(tmp_path):
    _settings(tmp_path, "{not json")
    assert _detect(tmp_path).code == "no"
