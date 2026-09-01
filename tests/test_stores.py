import json
import stat
from datetime import UTC, datetime

from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import (
    Credentials,
    FileCredentialStore,
    FileSessionStore,
    default_root,
)


def _session(user="jake", service="canvas"):
    return Session(
        user_id=user,
        service=service,
        storage_state={"cookies": [], "origins": []},
        created_at=datetime(2026, 8, 31, tzinfo=UTC),
    )


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_session_round_trip(tmp_path):
    store = FileSessionStore(tmp_path)
    s = _session()
    store.save(s)
    assert store.load("jake", "canvas") == s


def test_session_load_missing_returns_none(tmp_path):
    assert FileSessionStore(tmp_path).load("jake", "canvas") is None


def test_session_delete_is_idempotent(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session())
    store.delete("jake", "canvas")
    store.delete("jake", "canvas")
    assert store.load("jake", "canvas") is None


def test_sessions_are_isolated_per_user_and_service(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session("jake", "canvas"))
    store.save(_session("other", "canvas"))
    store.delete("other", "canvas")
    assert store.load("jake", "canvas") is not None


def test_session_file_is_0600_and_dirs_are_0700(tmp_path):
    store = FileSessionStore(tmp_path / "root")
    store.save(_session())
    path = tmp_path / "root" / "sessions" / "jake" / "canvas.json"
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    assert _mode(path.parent.parent) == 0o700


def test_session_survives_top_level_list(tmp_path):
    """A hand-edited or truncated file must not crash the server."""
    store = FileSessionStore(tmp_path)
    path = store._path("jake", "canvas")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([1, 2, 3]))
    assert store.load("jake", "canvas") is None


def test_session_survives_non_string_created_at(tmp_path):
    """A hand-edited or truncated file must not crash the server."""
    store = FileSessionStore(tmp_path)
    path = store._path("jake", "canvas")
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "user_id": "jake",
                "service": "canvas",
                "storage_state": {"cookies": [], "origins": []},
                "created_at": 123,
            }
        )
    )
    assert store.load("jake", "canvas") is None


def test_session_survives_invalid_json(tmp_path):
    """A hand-edited or truncated file must not crash the server."""
    store = FileSessionStore(tmp_path)
    path = store._path("jake", "canvas")
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert store.load("jake", "canvas") is None


def test_credentials_round_trip(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "hunter2"))
    assert store.read("jake") == Credentials("jakeg", "hunter2")


def test_credentials_read_missing_returns_none(tmp_path):
    assert FileCredentialStore(tmp_path).read("jake") is None


def test_credentials_delete_removes_only_that_user(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    store.write("other", Credentials("b", "2"))
    store.delete("jake")
    assert store.read("jake") is None
    assert store.read("other") == Credentials("b", "2")


def test_credentials_file_is_0600(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    path = tmp_path / "credentials.json"
    assert _mode(path) == 0o600
    assert _mode(tmp_path) == 0o700


def test_credentials_file_survives_corruption(tmp_path):
    """A hand-edited or truncated file must not crash the server."""
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    (tmp_path / "credentials.json").write_text("{not json")
    assert store.read("jake") is None


def test_credentials_password_not_in_repr():
    assert "hunter2" not in repr(Credentials("jakeg", "hunter2"))


def test_default_root_is_under_home():
    assert default_root().name == ".ubc-mcp"
    assert default_root().parent == default_root().parent.expanduser()
