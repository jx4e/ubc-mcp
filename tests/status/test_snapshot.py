import json
from datetime import UTC, datetime, timedelta

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.auth.manual import Device, save_device
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.status.installs import Installs
from ubc_mcp.status.snapshot import build_status, summary_text

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SAVED = datetime(2026, 11, 11, 9, 30, tzinfo=UTC)


def _session(service="canvas", value="SUPERSECRET"):
    state = {"cookies": [{"name": "s", "value": value, "domain": "canvas.ubc.ca"}]}
    return Session("u", service, state, SAVED)


def _probe(result):
    calls = []

    async def probe(session, target):
        calls.append(target)
        return result

    probe.calls = calls
    return probe


def _installs(code="no", desktop="no", projects=()):
    return lambda: Installs(desktop=desktop, code=code, code_projects=projects)


async def _build(tmp_path, probe, installs=None, **kw):
    return await build_status(
        "u",
        sessions=FileSessionStore(tmp_path),
        root=tmp_path,
        installs=installs or _installs(),
        probe=probe,
        now=lambda: NOW,
        **kw,
    )


async def test_never_signed_in(tmp_path):
    probe = _probe(True)
    status = await _build(tmp_path, probe)
    assert status["canvas"] == {"state": "never", "saved": None}
    assert status["piazza"] == {"state": "needs_canvas"}
    assert status["duo"] == {"days_left": None}
    assert probe.calls == []


async def test_working_session_reports_saved_date(tmp_path):
    FileSessionStore(tmp_path).save(_session())
    status = await _build(tmp_path, _probe(True))
    assert status["canvas"] == {"state": "working", "saved": "2026-11-11"}
    assert status["piazza"] == {"state": "first_use"}
    FileSessionStore(tmp_path).save(_session("piazza"))
    status = await _build(tmp_path, _probe(True))
    assert status["piazza"] == {"state": "ready"}


async def test_expired_session(tmp_path):
    FileSessionStore(tmp_path).save(_session())
    FileSessionStore(tmp_path).save(_session("piazza"))
    status = await _build(tmp_path, _probe(False))
    assert status["canvas"] == {"state": "expired", "saved": "2026-11-11"}
    assert status["piazza"] == {"state": "needs_canvas"}


async def test_unreachable_canvas_is_not_expired(tmp_path):
    FileSessionStore(tmp_path).save(_session())
    FileSessionStore(tmp_path).save(_session("piazza"))

    async def offline(session, target):
        raise ServiceUnreachable("Can't reach Canvas right now.")

    status = await _build(tmp_path, offline)
    assert status["canvas"] == {"state": "unreachable", "saved": "2026-11-11"}
    assert status["piazza"] == {"state": "needs_canvas"}
    assert summary_text(status).splitlines()[0] == "Canvas: can't reach Canvas right now"


async def test_duo_days_from_device_record_even_after_sign_out(tmp_path):
    save_device(tmp_path, Device(NOW + timedelta(days=12)))
    status = await _build(tmp_path, _probe(True))
    assert status["canvas"]["state"] == "never"
    assert status["duo"]["days_left"] in (11, 12)


async def test_duo_days_none_when_expired(tmp_path):
    save_device(tmp_path, Device(NOW - timedelta(days=1)))
    status = await _build(tmp_path, _probe(True))
    assert status["duo"] == {"days_left": None}


async def test_can_enable_only_for_project_scope(tmp_path):
    for code, expected in [("project", True), ("user", False), ("no", False), ("unknown", False)]:
        status = await _build(tmp_path, _probe(True), _installs(code=code))
        assert status["can_enable_user_scope"] is expected


async def test_installs_called_once_and_listed(tmp_path):
    n = []

    def installs():
        n.append(1)
        return Installs("yes", "project", ("/a", "/b"))

    status = await _build(tmp_path, _probe(True), installs)
    assert len(n) == 1
    assert status["installs"] == {"desktop": "yes", "code": "project", "code_projects": ["/a", "/b"]}


async def test_status_never_contains_cookie_values(tmp_path):
    FileSessionStore(tmp_path).save(_session())
    status = await _build(tmp_path, _probe(True))
    assert "SUPERSECRET" not in json.dumps(status)
    assert "SUPERSECRET" not in summary_text(status)


def test_summary_text_example():
    status = {
        "canvas": {"state": "working", "saved": "2026-11-11"},
        "piazza": {"state": "ready"},
        "duo": {"days_left": 12},
        "installs": {"desktop": "yes", "code": "project", "code_projects": ["/Users/jake/Projects/ubc-mcp"]},
        "can_enable_user_scope": True,
    }
    assert summary_text(status) == (
        "Canvas: working (signed in 2026-11-11)\n"
        "Piazza: ready\n"
        "Duo: remembers this device for 12 more days\n"
        "Claude Desktop: installed\n"
        "Claude Code: only in /Users/jake/Projects/ubc-mcp"
    )


def test_summary_text_other_states():
    status = {
        "canvas": {"state": "expired", "saved": "2026-11-11"},
        "piazza": {"state": "needs_canvas"},
        "duo": {"days_left": None},
        "installs": {"desktop": "unknown", "code": "user", "code_projects": []},
        "can_enable_user_scope": False,
    }
    text = summary_text(status)
    assert "Canvas: expired (signed in 2026-11-11)" in text
    assert "Piazza: needs Canvas sign-in" in text
    assert "Duo: will ask next time" in text
    assert "Claude Desktop: couldn't check" in text
    assert "Claude Code: everywhere" in text
    never = {**status, "canvas": {"state": "never", "saved": None},
             "piazza": {"state": "first_use"},
             "installs": {"desktop": "no", "code": "no", "code_projects": []}}
    text = summary_text(never)
    assert "Canvas: not signed in" in text
    assert "Piazza: signs in on first use" in text
    assert "Claude Desktop: not installed" in text
    assert "Claude Code: not installed" in text
    unk = {**status, "installs": {"desktop": "no", "code": "unknown", "code_projects": []}}
    assert "Claude Code: couldn't check" in summary_text(unk)


async def test_naive_device_record_does_not_crash(tmp_path):
    (tmp_path / "device.json").write_text('{"duo_trust_expires_at": "2026-12-20T00:00:00"}')
    status = await _build(tmp_path, _probe(True))
    assert status["duo"]["days_left"] == 29


async def test_one_day_left_is_singular(tmp_path):
    save_device(tmp_path, Device(NOW + timedelta(days=1, hours=1)))
    status = await _build(tmp_path, _probe(True))
    assert status["duo"]["days_left"] == 1
    assert "Duo: remembers this device for 1 more day\n" in summary_text(status) + "\n"
