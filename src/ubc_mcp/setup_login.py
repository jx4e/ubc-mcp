"""Set up CWL credentials from a terminal, with no MCP client or agent involved.

    uv run ubc-mcp-login                 # prompt, sign in once (Duo push), save
    uv run ubc-mcp-login --no-verify     # prompt and save, without signing in

Meant for installation. By default it performs one real sign-in, so a typo
is caught here rather than at the first tool call, and the session it saves
carries Duo's trust cookie: later sign-ins from the MCP server are then
silent until that trust expires.

Writes the same files the server reads (see "Where your data lives" in the
README), so the password is stored in plaintext under 0600.
"""

import argparse
import asyncio
import getpass
import os
import sys
from datetime import UTC, datetime
from typing import Callable

from .auth.errors import CredentialsRejected, UbcAuthError
from .auth.flow import BrowserRunner, PlaywrightRunner
from .auth.session import Session
from .auth.stores import (
    CredentialStore,
    Credentials,
    FileCredentialStore,
    FileSessionStore,
    SessionStore,
)
from .auth.targets import TARGETS, get_target
from .server import current_user_id

MAX_ATTEMPTS = 3

Prompt = Callable[[str | None], Credentials]


def prompt_terminal(default_username: str | None) -> Credentials:
    """Ask on the terminal. The password is read without echo."""
    hint = f" [{default_username}]" if default_username else ""
    while True:
        username = input(f"CWL username{hint}: ").strip() or (default_username or "")
        if username:
            break
        print("A username is required.", file=sys.stderr)
    while True:
        password = getpass.getpass("CWL password: ")
        if password:
            return Credentials(username, password)
        print("A password is required.", file=sys.stderr)


async def setup(
    user_id: str,
    service: str,
    *,
    verify: bool,
    prompt: Prompt,
    sessions: SessionStore,
    credentials: CredentialStore,
    browser: BrowserRunner | None = None,
    say: Callable[[str], None] = print,
) -> None:
    """Collect credentials and store them, signing in first unless told not to.

    Nothing is written until CWL has accepted the password, so a failed run
    leaves any previously saved password in place.
    """
    stored = credentials.read(user_id)
    default_username = stored.username if stored is not None else None

    if not verify:
        credentials.write(user_id, prompt(default_username))
        say("Saved. Not verified: the first sign-in will show whether it works.")
        return

    target = get_target(service)
    browser = browser or PlaywrightRunner()
    previous = sessions.load(user_id, service)
    # Reuse the old cookies so a Duo trust that is still valid spares a push.
    seed = previous.storage_state if previous is not None else None

    async def report(msg: str) -> None:
        say(msg)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        creds = prompt(default_username)
        default_username = creds.username
        say(f"Signing in to {service}...")
        try:
            state = await browser.run(target, creds, report, seed)
        except CredentialsRejected:
            if attempt == MAX_ATTEMPTS:
                raise
            say("CWL rejected that username or password. Try again.")
            continue
        break

    credentials.write(user_id, creds)
    sessions.save(Session(
        user_id=user_id,
        service=service,
        storage_state=state,
        created_at=datetime.now(UTC),
    ))
    say(f"Signed in to {service}. Credentials and session saved.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ubc-mcp-login",
        description="Save your CWL credentials for ubc-mcp, from the terminal.",
    )
    parser.add_argument(
        "--service", default="canvas", choices=sorted(TARGETS),
        help="service to sign in to when verifying (default: canvas)",
    )
    parser.add_argument(
        "--no-verify", action="store_true",
        help="save the credentials without signing in (no Duo push)",
    )
    args = parser.parse_args(argv)

    credentials = FileCredentialStore()
    print(f"Credentials will be stored in plaintext at {credentials.path} (mode 0600).")
    if os.environ.get("UBC_CWL_USERNAME") or os.environ.get("UBC_CWL_PASSWORD"):
        print(
            "Note: UBC_CWL_USERNAME/UBC_CWL_PASSWORD are set in this shell. "
            "Where the server sees them too, they take precedence over the file."
        )
    if not args.no_verify:
        print("A Duo push may be sent to your phone; approve it when it arrives.")

    try:
        asyncio.run(setup(
            current_user_id(),
            args.service,
            verify=not args.no_verify,
            prompt=prompt_terminal,
            sessions=FileSessionStore(),
            credentials=credentials,
        ))
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled. Nothing was changed.", file=sys.stderr)
        return 130
    except UbcAuthError as exc:
        print(f"Sign-in failed: {exc} Nothing was saved.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
