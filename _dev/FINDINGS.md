# Canvas CWL discovery findings

Captured 2026-09-09 from a real login by the account owner, via
`_dev/discover_canvas.py`. Raw capture in `_dev/fixtures/` (gitignored — it
contains authenticated API response bodies with personal data).

## Auth chain

`https://canvas.ubc.ca/` redirects **straight** to the identity provider —
no interstitial, no "Login with CWL" button:

| Stage | URL |
|---|---|
| entry | `https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO?execution=e1s1` |
| after CWL submit | `https://api-ee00e039.duosecurity.com/prompt/<id>?authkey=...` |
| after Duo | `https://canvas.ubc.ca/` |

Duo is a **full-page redirect**, not an iframe, so `ServiceTarget.is_duo()`'s
host check is the right test. The Duo host is per-tenant
(`api-ee00e039.duosecurity.com`), so match the `duosecurity.com` suffix, never
the full host.

## CWL form — the real markup

```html
<input type="hidden" name="csrf_token" value="...">
<input class="form-element" id="username" name="j_username" type="text" autofocus>
<input class="form-element" id="password" name="j_password" type="password">
<button class="... btn" type="submit" name="_eventId_proceed" onclick="...">
```

**The field names are `j_username` / `j_password`** (Shibboleth convention), so
the module's original first candidate `input[name='username']` matched **zero
elements**. It still worked only because a comma-joined selector resolves to the
first *matching* element — luck, not design.

Confirmed selector counts on the live page:

| Candidate | Matches |
|---|---|
| `input[name='username']` | **0** |
| `input#username` | 1 |
| `input[type='text']` | 1 (same element) |
| `input[name='password']` | **0** |
| `input#password` | 1 |
| `input[type='password']` | 1 (same element) |
| `button[type='submit']` | 1 |
| `button[name='_eventId_proceed']` | 1 (**same element** — one button carries both) |
| `input[type='submit']`, `#cwl-login-button` | 0 |

**Resolution:** use single selectors, not comma lists. This also retires the
deferred risk that `fill`/`click` take the first DOM match from a list.

## Session probe — the important negative result

`https://canvas.ubc.ca/api/v1/users/self`

| State | Status | Content-Type | Redirect |
|---|---|---|---|
| unauthenticated | **401** | `application/json` | none |
| authenticated | **200** | `application/json` | none |

It answers a clean 401 rather than 200-with-an-HTML-login-page, so
`probe_session`'s "2xx means valid, no redirects followed" rule is correct as
built. Same result for `/api/v1/users/self/profile` and `/api/v1/courses`.

## Cookies — and a bug this exposed

15 cookies. Names and expiries only; values were never recorded.

**`authentication.ubc.ca` (the CWL identity provider)**

| Cookie | Expiry |
|---|---|
| `__Host-shib_idp_session` | **session cookie** (no expiry) |
| `__Host-JSESSIONID` | **session cookie** |
| `AWSALB`, `AWSALBCORS` | 7 days (load-balancer stickiness, not auth) |

The IdP session is a browser-session cookie. Playwright's `storage_state`
persists those, so it survives a round-trip mechanically, but its server-side
lifetime is unknown and not observable from here. This partly answers the
spec's open question: nothing on disk expires it, so how often a browser is
needed depends on Shibboleth's server-side timeout.

**`api-ee00e039.duosecurity.com`**

| Cookie | Expiry | Window |
|---|---|---|
| `browsertrust` + ids | 2026-10-09 | **30 days — this is device trust** |
| `fsc` + id | 2026-10-09 | 30 days |
| `trc` + ids | 2027-10-14 | ~13 months |
| `hac` + ids | 2027-10-14 | ~13 months |
| `lam` + ids | 2027-09-09 | ~12 months |
| `auth-sid-c`, `auth-sid-c-init-...` | session | |

> **BUG FOUND.** `Session.duo_trust_expires_at()` took the **maximum** future
> expiry across all `duosecurity.com` cookies, on the stated reasoning that
> Duo's trust-cookie *name* is an unstable implementation detail. That
> reasoning was wrong: the maximum is `trc`/`hac` at ~13 months, while the
> actual device-trust window is `browsertrust` at 30 days. `ubc_auth_status`
> would have reported "Duo trust valid for 399 day(s)" when a push was in fact
> due in 30. Fixed by matching the `browsertrust` name prefix.

**`canvas.ubc.ca`**: `canvas_session`, `_csrf_token`, `log_session_id` — all
session cookies. Plus `last_known_canvas_host` on `sso.canvaslms.com`.

## Still unconfirmed: the Duo trust-button selector

The census of `#trust-browser-button` and the two text candidates returned
**0 matches** — but that is a flaw in the discovery script, not evidence about
the page. The census ran on a fixed 6-second timer, before the push was
approved, so the "Is this your device?" prompt had not rendered yet. The
screenshot taken afterwards clearly shows it.

`cwl.py` polls for these selectors in a loop rather than checking once, so it
would find the button whenever it appears. `#trust-browser-button` remains the
working hypothesis and is unverified. It can only be re-captured once the
30-day trust window lapses (2026-10-09) — `discover_canvas.py` has since been
fixed to census the trust button *after* approval.

If the module ever sends a push on every login instead of once a month, this
selector is the first thing to check.
