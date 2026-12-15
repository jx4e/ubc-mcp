import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

from ubc_mcp.auth.errors import LoginCancelled, ServiceUnreachable, SignInInProgress
from ubc_mcp.auth.manual import (
    Device,
    SignInLock,
    clear_after_close,
    forget_device,
    load_device,
    save_device,
    sign_in,
)
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.auth.targets import CANVAS


def state_with_duo(days: int) -> dict:
    expires = (datetime.now(UTC) + timedelta(days=days)).timestamp()
    return {
        "cookies": [
            {
                "name": "browsertrust",
                "value": "x",
                "domain": "api-x.duosecurity.com",
                "path": "/",
                "expires": expires,
            },
            {"name": "_c", "value": "y", "domain": "canvas.ubc.ca", "path": "/", "expires": -1},
        ],
        "origins": [],
    }


class FakeWindow:
    def __init__(self, state=None, raises=None):
        self.state, self.raises = state, raises

    async def run(self, target, profile_dir, timeout):
        assert profile_dir.is_dir()
        if self.raises:
            raise self.raises
        return self.state


def fake_probe(result: bool):
    async def probe(session, target):
        return result

    return probe


async def test_sign_in_saves_the_session_and_device_trust(tmp_path):
    store = FileSessionStore(tmp_path)
    s = await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas").created_at == s.created_at
    assert 19 <= (load_device(tmp_path).duo_trust_expires_at - datetime.now(UTC)).days <= 20
    assert not (tmp_path / "sign-in.lock").exists()
    assert (tmp_path / "browser-profile").stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "device.json").stat().st_mode & 0o777 == 0o600


async def test_closed_window_cancels_saves_nothing_and_releases_the_lock(tmp_path):
    store = FileSessionStore(tmp_path)
    with pytest.raises(LoginCancelled):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(raises=LoginCancelled("x")),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas") is None
    assert not (tmp_path / "sign-in.lock").exists()


async def test_failed_probe_after_reaching_canvas_saves_nothing(tmp_path):
    store = FileSessionStore(tmp_path)
    with pytest.raises(ServiceUnreachable):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(False))
    assert store.load("jake", "canvas") is None
    assert not (tmp_path / "sign-in.lock").exists()


def test_lock_held_by_a_live_other_pid_raises(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()


def test_lock_from_a_dead_pid_is_stale_and_taken(tmp_path):
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (tmp_path / "sign-in.lock").write_text(str(dead.pid))
    lock = SignInLock(tmp_path / "sign-in.lock")
    assert not lock.held_elsewhere()
    lock.acquire()
    assert (tmp_path / "sign-in.lock").read_text() == str(os.getpid())
    lock.release()
    assert not (tmp_path / "sign-in.lock").exists()


def test_held_elsewhere_reports_a_live_other_pid(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    assert SignInLock(tmp_path / "sign-in.lock").held_elsewhere()


def test_device_survives_without_a_session_and_forget_device_removes_it(tmp_path):
    (tmp_path / "browser-profile").mkdir()
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    assert load_device(tmp_path).duo_trust_expires_at is not None
    forget_device(tmp_path)
    assert load_device(tmp_path).duo_trust_expires_at is None
    assert not (tmp_path / "browser-profile").exists()


def test_load_device_tolerates_a_corrupt_file(tmp_path):
    (tmp_path / "device.json").write_text("{nope")
    assert load_device(tmp_path).duo_trust_expires_at is None


def test_fresh_empty_lock_file_counts_as_held(tmp_path):
    (tmp_path / "sign-in.lock").write_text("")
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()


def test_old_empty_lock_file_is_stale(tmp_path):
    path = tmp_path / "sign-in.lock"
    path.write_text("")
    old = path.stat().st_mtime - 60
    os.utime(path, (old, old))
    SignInLock(path).acquire()
    assert path.read_text() == str(os.getpid())


def test_second_acquire_in_the_same_process_raises(tmp_path):
    first = SignInLock(tmp_path / "sign-in.lock")
    first.acquire()
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()
    first.release()
    SignInLock(tmp_path / "sign-in.lock").acquire()


async def test_overlapping_sign_ins_in_one_process_are_refused(tmp_path):
    gate = asyncio.Event()

    class SlowWindow(FakeWindow):
        async def run(self, target, profile_dir, timeout):
            await gate.wait()
            return self.state

    store = FileSessionStore(tmp_path)
    first = asyncio.create_task(
        sign_in("jake", CANVAS, sessions=store, window=SlowWindow(state_with_duo(20)),
                root=tmp_path, probe=fake_probe(True))
    )
    await asyncio.sleep(0)
    with pytest.raises(SignInInProgress):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert (tmp_path / "sign-in.lock").exists()
    gate.set()
    await first
    assert not (tmp_path / "sign-in.lock").exists()


async def test_clear_after_close_never_masks_the_original_error(tmp_path):
    async def launch():
        raise RuntimeError("profile locked")

    async def clear(ctx):
        raise AssertionError("not reached")

    with pytest.raises(LoginCancelled):
        try:
            raise LoginCancelled("Sign-in cancelled.")
        finally:
            await clear_after_close(launch, clear)


async def test_clear_after_close_clears_and_closes_the_cleaner():
    events = []

    class Ctx:
        async def close(self):
            events.append("close")

    async def launch():
        return Ctx()

    async def clear(ctx):
        events.append("clear")
        raise RuntimeError("boom")

    await clear_after_close(launch, clear)
    assert events == ["clear", "close"]


@pytest.mark.parametrize("raw", ["2026-12-20T00:00:00", "2026-12-20"])
def test_load_device_treats_naive_value_as_utc(tmp_path, raw):
    (tmp_path / "device.json").write_text(f'{{"duo_trust_expires_at": "{raw}"}}')
    assert load_device(tmp_path).duo_trust_expires_at == datetime(2026, 12, 20, tzinfo=UTC)
