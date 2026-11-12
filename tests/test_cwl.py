import pytest

from ubc_mcp.auth.cwl import code_message, perform_cwl_login
from ubc_mcp.auth.errors import CredentialsRejected, DuoNotApproved
from ubc_mcp.auth.stores import Credentials
from ubc_mcp.auth.targets import CANVAS

CREDS = Credentials("jakeg", "hunter2")

CANVAS_URL = "https://canvas.ubc.ca/?login_success=1"
IDP_URL = "https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO"
DUO_URL = "https://api-abc123.duosecurity.com/frame/prompt"


class FakePage:
    """A scripted page. `script` maps an action to the URL it lands on;
    `url_after_polls` advances the URL as the flow polls, which is how a Duo
    approval arriving late is simulated."""

    def __init__(self, *, start_url, on_submit=None, visible=(), url_after_polls=None,
                 texts=None, texts_after_polls=None):
        self._url = start_url
        self._on_submit = on_submit
        self._visible = set(visible)
        self._url_after_polls = url_after_polls or {}
        self._texts = dict(texts or {})
        self._texts_after_polls = texts_after_polls or {}
        self.polls = 0
        self.filled: dict[str, str] = {}
        self.clicked: list[str] = []
        self.goto_urls: list[str] = []

    @property
    def url(self) -> str:
        return self._url

    async def goto(self, url: str) -> None:
        self.goto_urls.append(url)
        self._url = url

    async def fill(self, selector: str, value: str) -> None:
        self.filled[selector] = value

    async def click(self, selector: str) -> None:
        self.clicked.append(selector)
        if self._on_submit is not None and selector not in self._visible:
            self._url = self._on_submit

    async def is_visible(self, selector: str) -> bool:
        return selector in self._visible

    async def inner_text(self, selector: str) -> str | None:
        return self._texts.get(selector)

    def hide(self, selector: str) -> None:
        self._visible.discard(selector)

    def tick(self) -> None:
        self.polls += 1
        if self.polls in self._url_after_polls:
            self._url = self._url_after_polls[self.polls]
        if self.polls in self._texts_after_polls:
            self._texts.update(self._texts_after_polls[self.polls])


def make_clock(page):
    """A monotonic clock that advances one second per call and ticks the page,
    so polling loops make progress without real time passing."""
    t = {"now": 0.0}

    async def sleep(_seconds):
        page.tick()

    def monotonic():
        t["now"] += 1.0
        return t["now"]

    return sleep, monotonic


class Recorder:
    """Collects the status messages the flow reports."""

    def __init__(self):
        self.statuses = []

    async def __call__(self, msg):
        self.statuses.append(msg)


async def test_already_authenticated_on_arrival_does_nothing():
    page = FakePage(start_url=CANVAS_URL)
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic)
    assert page.filled == {}
    assert page.clicked == []


async def test_straight_through_when_duo_trust_still_valid():
    """CWL submit lands directly on Canvas: trust cookie was good, no push."""
    page = FakePage(start_url=IDP_URL, on_submit=CANVAS_URL)
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    assert page.filled  # credentials were entered
    assert not any("phone" in s.lower() for s in report.statuses)


async def test_push_then_approval_then_trust_button():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=["#trust-browser-button"],
        url_after_polls={3: CANVAS_URL},  # trust click redirects back to Canvas
    )
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    assert "#trust-browser-button" in page.clicked
    assert any("phone" in s.lower() for s in report.statuses)
    assert CANVAS.is_authenticated(page.url)


async def test_approval_without_trust_prompt_still_succeeds():
    """Some Duo configs skip the trust prompt and go straight to the service."""
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL, url_after_polls={2: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic)
    assert "#trust-browser-button" not in page.clicked


async def test_wrong_password_rejected_fast():
    """Never leaves the IdP and the password field is still on screen."""
    page = FakePage(
        start_url=IDP_URL,
        on_submit=IDP_URL,
        visible=["input#password"],
    )
    sleep, monotonic = make_clock(page)
    with pytest.raises(CredentialsRejected):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                reject_timeout=5.0)


async def test_slow_but_valid_login_is_not_reported_as_rejected():
    """Still on the IdP when the reject window closes, but no password field:
    that is a slow redirect, not a rejection."""
    page = FakePage(start_url=IDP_URL, on_submit=IDP_URL, url_after_polls={8: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                            reject_timeout=5.0)


async def test_push_never_approved_raises_duo_not_approved():
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL)
    sleep, monotonic = make_clock(page)
    with pytest.raises(DuoNotApproved):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                duo_timeout=10.0)


async def test_duo_verification_code_is_reported_then_approval_succeeds():
    """Verified Push: Duo shows a number to type into Duo Mobile. The flow
    must pass it on to the human and keep waiting for the approval."""
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=[".verification-code"],
        texts={".verification-code": " 482 \n"},
        url_after_polls={3: CANVAS_URL},
    )
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    assert code_message("482") in report.statuses
    assert report.statuses.count(code_message("482")) == 1, "same code reported twice"
    assert CANVAS.is_authenticated(page.url)


async def test_duo_code_found_in_page_text_when_element_is_renamed():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        texts={"body": "Verify it's you\nEnter code in Duo Mobile\n731\nOther options"},
        url_after_polls={2: CANVAS_URL},
    )
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    assert code_message("731") in report.statuses


async def test_new_duo_code_after_resend_is_reported():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=[".verification-code"],
        texts={".verification-code": "111"},
        texts_after_polls={2: {".verification-code": "222"}},
        url_after_polls={4: CANVAS_URL},
    )
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    codes = [s for s in report.statuses if s.startswith("Duo code")]
    assert codes == [code_message("111"), code_message("222")]


async def test_duo_code_never_approved_still_times_out():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=[".verification-code"],
        texts={".verification-code": "482"},
    )
    sleep, monotonic = make_clock(page)
    with pytest.raises(DuoNotApproved):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                duo_timeout=10.0)


async def test_no_secret_appears_in_any_status_message():
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL, url_after_polls={2: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    report = Recorder()
    await perform_cwl_login(page, CANVAS, CREDS, report, sleep=sleep, monotonic=monotonic)
    joined = " ".join(report.statuses)
    assert "hunter2" not in joined
    assert "jakeg" not in joined


async def test_credentials_rejected_message_has_no_password():
    page = FakePage(start_url=IDP_URL, on_submit=IDP_URL, visible=["input#password"])
    sleep, monotonic = make_clock(page)
    with pytest.raises(CredentialsRejected) as exc:
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                reject_timeout=5.0)
    assert "hunter2" not in str(exc.value)


async def test_trust_click_waits_for_return_to_canvas():
    """After clicking Duo's trust button the flow must keep waiting until the
    browser has redirected back to an authenticated Canvas page. Returning
    while still on Duo means storage_state is captured before Canvas sets the
    authenticated session cookie, and the saved session then 401s — the exact
    failure the live Canvas test hit."""
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=["#trust-browser-button"],
        url_after_polls={4: CANVAS_URL},  # the post-Duo redirect lands later
    )
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic)
    assert "#trust-browser-button" in page.clicked
    assert CANVAS.is_authenticated(page.url), (
        "flow returned while still on Duo, before the session was authenticated"
    )
