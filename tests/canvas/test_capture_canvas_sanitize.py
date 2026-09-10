"""Unit tests for _dev/capture_canvas.py's sanitiser.

_dev/ is developer tooling, not part of the installed ubc_mcp package, so
the module is loaded directly from its file path rather than imported by
dotted name. It is pure (no I/O at import time beyond defining names), so
loading it here is safe and cheap.
"""

import importlib.util
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[2] / "_dev" / "capture_canvas.py"
_spec = importlib.util.spec_from_file_location("capture_canvas", _MODULE_PATH)
capture_canvas = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capture_canvas)

sanitize = capture_canvas.sanitize


def _query_dict(url: str) -> dict:
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def test_nested_calendar_ics_is_redacted():
    """A Course object's unauthenticated calendar feed URL must not survive,
    however deeply it is nested."""
    raw = {
        "id": 1,
        "calendar": {"ics": "https://canvas.ubc.ca/feeds/calendars/course_abc123.ics"},
    }
    out = sanitize(raw)
    assert out["calendar"] == "<redacted>"


def test_bare_ics_key_is_redacted_even_when_not_under_calendar():
    raw = {"ics": "https://canvas.ubc.ca/feeds/calendars/user_xyz789.ics"}
    out = sanitize(raw)
    assert out["ics"] == "<redacted>"


@pytest.mark.parametrize("param", ["verifier", "access_token", "session_token"])
def test_url_with_a_known_token_param_is_scrubbed_but_key_survives(param):
    url = f"https://canvas.ubc.ca/files/123/download?{param}=SUPERSECRETVALUE&download_frd=1"
    out = sanitize({"url": url})

    assert "url" in out, "the structural key must survive scrubbing"
    assert "SUPERSECRETVALUE" not in out["url"], "the token value must not survive"

    query = _query_dict(out["url"])
    assert query[param] == "<redacted>"
    # Everything else in the URL — including sibling query params — is left
    # alone, so the fixture still shows this is a download URL with a
    # verifier-style parameter, just not what the parameter's value was.
    assert query["download_frd"] == "1"
    assert out["url"].startswith("https://canvas.ubc.ca/files/123/download?")


def test_plain_url_with_no_token_param_is_left_intact():
    """Over-redacting every URL would defeat the fixtures' purpose: `url` is
    often exactly the field a fixture needs to prove exists and is well
    formed."""
    url = "https://canvas.ubc.ca/courses/123/assignments/456"
    out = sanitize({"url": url})
    assert out["url"] == url


def test_non_url_text_containing_token_looking_substring_is_untouched():
    """Only genuine URLs (a real scheme) are considered for value-scrubbing —
    free text that happens to contain 'verifier=' is not treated as a URL."""
    note = "ask the instructor whether verifier=1 means anything here"
    out = sanitize({"note": note})
    assert out["note"] == note


def test_redact_keys_still_blanks_identifying_fields_outright():
    """The key-based redaction from the original brief keeps working
    alongside the new value-level URL scrubbing."""
    raw = {
        "name": "Jane Q. Student",
        "email": "jane@example.com",
        "secure_params": "eyJhbGciOiJIUzI1NiJ9.fake.jwt",
    }
    out = sanitize(raw)
    assert out == {
        "name": "<redacted>",
        "email": "<redacted>",
        "secure_params": "<redacted>",
    }


def test_sanitize_recurses_into_lists_of_dicts():
    raw = {
        "attachments": [
            {"url": "https://canvas.ubc.ca/files/1/download?verifier=ABC"},
            {"url": "https://canvas.ubc.ca/files/2/download"},
        ]
    }
    out = sanitize(raw)
    assert "ABC" not in out["attachments"][0]["url"]
    assert out["attachments"][1]["url"] == "https://canvas.ubc.ca/files/2/download"
