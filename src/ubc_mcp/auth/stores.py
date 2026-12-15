"""On-disk persistence. Everything here takes a root path so tests never
touch the real home directory, and nothing here knows about MCP.

Credentials are stored as plaintext under 0600. This is a deliberate,
documented choice — see the "Credential storage" section of the design spec.
Do not add encryption here: with no OS keystore the key would live beside the
ciphertext, which would mislead users rather than protect them.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .session import Session

DIR_MODE = 0o700
FILE_MODE = 0o600


def default_root() -> Path:
    return Path.home() / ".ubc-mcp"


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)


def _mkdir_private(path: Path, root: Path) -> None:
    """Create `path` and every directory between `root` and it, all 0700."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, DIR_MODE)
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        current.mkdir(exist_ok=True)
        os.chmod(current, DIR_MODE)


def _write_private(path: Path, payload: dict, root: Path) -> None:
    """Write 0600 without ever leaving a world-readable window: create the
    file with restrictive permissions, then write into it."""
    _mkdir_private(path.parent, root)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "w") as fh:
        json.dump(payload, fh)
    os.chmod(path, FILE_MODE)


class SessionStore(Protocol):
    def load(self, user_id: str, service: str) -> Session | None: ...
    def save(self, session: Session) -> None: ...
    def delete(self, user_id: str, service: str) -> None: ...


class FileSessionStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    def _path(self, user_id: str, service: str) -> Path:
        return self.root / "sessions" / user_id / f"{service}.json"

    def load(self, user_id: str, service: str) -> Session | None:
        path = self._path(user_id, service)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        try:
            return Session.from_json(data)
        except (KeyError, ValueError, TypeError):
            return None

    def save(self, session: Session) -> None:
        _write_private(
            self._path(session.user_id, session.service), session.to_json(), self.root
        )

    def delete(self, user_id: str, service: str) -> None:
        self._path(user_id, service).unlink(missing_ok=True)


class CredentialStore(Protocol):
    def read(self, user_id: str) -> Credentials | None: ...
    def write(self, user_id: str, creds: Credentials) -> None: ...
    def delete(self, user_id: str) -> None: ...


class FileCredentialStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    @property
    def path(self) -> Path:
        return self.root / "credentials.json"

    def _all(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text())
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def read(self, user_id: str) -> Credentials | None:
        entry = self._all().get(user_id)
        if not isinstance(entry, dict):
            return None
        try:
            return Credentials(entry["username"], entry["password"])
        except KeyError:
            return None

    def write(self, user_id: str, creds: Credentials) -> None:
        data = self._all()
        data[user_id] = {"username": creds.username, "password": creds.password}
        _write_private(self.path, data, self.root)

    def delete(self, user_id: str) -> None:
        data = self._all()
        if data.pop(user_id, None) is not None:
            _write_private(self.path, data, self.root)


def remove_legacy_credentials(root: Path) -> bool:
    """Delete the stored-password file from earlier versions. True if one was removed."""
    path = Path(root) / "credentials.json"
    if not path.exists():
        return False
    path.unlink()
    return True
