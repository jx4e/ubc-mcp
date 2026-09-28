#!/usr/bin/env bash
# Install ubc-mcp: dependencies, the headless browser, and optionally your
# CWL sign-in and registration with Claude Code.
#
#     ./install.sh
#
# Safe to re-run: every step either skips work that is already done or asks
# before redoing it.

set -euo pipefail

cd "$(dirname "$0")"
REPO_DIR="$(pwd)"

step() { printf '\n==> %s\n' "$1"; }

# Asks a yes/no question on the terminal; Enter picks the default.
ask() {
    local prompt="$1" default="$2" hint reply
    if [ "$default" = y ]; then hint="[Y/n]"; else hint="[y/N]"; fi
    read -r -p "$prompt $hint " reply || reply=""
    reply="${reply:-$default}"
    [[ "$reply" =~ ^[Yy] ]]
}

if ! command -v uv >/dev/null 2>&1; then
    echo "uv is not installed. Install it first: https://docs.astral.sh/uv/" >&2
    exit 1
fi

step "Installing Python dependencies"
uv sync

step "Installing Chromium for Playwright"
uv run playwright install chromium

step "CWL sign-in"
echo "Saving your CWL credentials now means no agent has to start the first"
echo "sign-in. The password is stored in plaintext at ~/.ubc-mcp/credentials.json."
if ask "Sign in now?" y; then
    # A failed or cancelled sign-in should not abort the rest of the install.
    uv run ubc-mcp-login || echo "Sign-in did not complete. Run 'uv run ubc-mcp-login' later."
else
    echo "Skipped. Run 'uv run ubc-mcp-login' any time, or sign in through ubc_login."
fi

step "Claude Code"
if ! command -v claude >/dev/null 2>&1; then
    echo "The claude CLI was not found, so ubc-mcp was not registered. To do it later:"
    echo "  claude mcp add -s user ubc -- uv --directory \"$REPO_DIR\" run ubc-mcp"
elif claude mcp get ubc >/dev/null 2>&1; then
    echo "An MCP server named 'ubc' is already registered; leaving it alone."
    echo "To replace it: claude mcp remove ubc, then re-run this script."
elif ask "Add ubc-mcp to Claude Code (available in all your projects)?" y; then
    claude mcp add -s user ubc -- uv --directory "$REPO_DIR" run ubc-mcp
else
    echo "Skipped. To add it later:"
    echo "  claude mcp add -s user ubc -- uv --directory \"$REPO_DIR\" run ubc-mcp"
fi

step "Done"
