# Course Sites Module — Design

**Date:** 2026-09-13
**Status:** Approved (owner delegated the design decisions on 2026-09-13)
**Scope:** `ubc_mcp.sites` — read-only access to public course websites, and
a cross-source `ubc_whats_due`
**Depends on:** `docs/superpowers/specs/2026-09-09-canvas-module-design.md`
(built, merged)

## Purpose

Some UBC courses keep their coursework off Canvas, on an instructor's own
website. For those courses the Canvas tools answer "what is due" with nothing,
which reads as "nothing is due" — the worst available failure. This module
reads those sites so that deadlines, exams, lecture slides and readings are
available to the same questions the Canvas module already answers.

## What the sites actually look like

Three sites were inspected on 2026-09-13. They are **public** — plain HTML
with no CWL redirect — so nothing here touches the auth package.

| Course | Site | Shape |
|---|---|---|
| CPSC 340 | `students.cs.ubc.ca/~cs-340/` | One page. A 40-row table (Date, Slides, Readings, Homework). Release is a link "Assignment 2 (pdf)"; the deadline is bare text "Assignment 1 due" on a later row. Dates are "Sep 21" with no year. Slide cells are never closed, so the readings and homework cells nest inside them. |
| CPSC 424 | `students.cs.ubc.ca/~cs-424/` | A hub page. Deadlines on `assn_index.html` as `<li>Assignment 1 (due 2026-09-25)</li>`, some with a PDF link, some not, day not zero-padded. Midterms as prose in an Administrative table: "(Tentative) October 6, 2026 and November 3, 2026". Slides on `slide_index.html`, undated. Latin-1. |
| STAT 302 | `ubc-stat.github.io/stat-302/` | Quarto. `pages/schedule.html` has a table (Class #, Date, Topic, Chapter, Assessments). Dates are "Friday, Sep 11". Checkpoints and midterms both live in Assessments; holiday rows have a date and nothing else. `pages/modules.html` lists slides per lecture number. |

Three sites, three structures, and the differences are structural rather than
cosmetic. That rules out a generic scraper (see "Alternatives considered").

## Constraints

1. **Read-only.** GET only. Nothing here can submit, post, or log in.
2. **No authentication.** These pages are public. The module must never send
   a session cookie to them.
3. **No browser.** `httpx` and BeautifulSoup only.
4. **A parser that finds nothing must say so.** An empty list from a changed
   layout would read as "no deadlines". Each parser raises
   `SiteLayoutChanged` when it cannot find the structure it expects.
5. **Fixtures are the real pages.** The pages are public and small (8–30 KB),
   so captured copies are committed under `tests/sites/fixtures/` and the
   parsers are tested against them.

## Architecture

```
src/ubc_mcp/sites/
  __init__.py
  model.py      # SiteItem, Link, Kind — the one shape every parser produces
  errors.py     # SiteError, SiteLayoutChanged, UnknownCourse
  dates.py      # "Sep 21" / "Friday, Sep 11" / "2026-10-2" / "October 6, 2026" -> date
  html.py       # own_text / own_links (nesting-safe), table_by_headers, soup()
  fetch.py      # SiteFetcher: httpx GET -> bytes; ServiceUnreachable on failure
  registry.py   # CourseSite records; course_key() from Canvas codes and user input
  cs340.py      # parse(pages, term) -> list[SiteItem]
  cs424.py
  stat302.py
  tools.py      # schedule(), deadlines() — plain async functions
src/ubc_mcp/digest.py   # whats_due(): Canvas + sites, one sorted list
```

`server.py` registers `ubc_course_schedule` and `ubc_whats_due`, and drops
`ubc_canvas_whats_due` (its body in `canvas/tools.py` stays, as the Canvas half
of the digest).

### The one shape

```python
Kind = Literal["lecture", "release", "due", "exam", "note"]

@dataclass(frozen=True)
class Link:
    text: str
    url: str            # absolute

@dataclass(frozen=True)
class SiteItem:
    course: str         # "CPSC 340"
    kind: Kind
    title: str          # "Assignment 2", "Least Squares", "Midterm 1"
    date: date | None   # None for undated material (CPSC 424 slides)
    links: tuple[Link, ...] = ()
    detail: str | None = None   # "Chapter 2.3", "on 1.2 - 1.4", "(Tentative)"
```

Every parser turns its pages into a list of these. Nothing downstream knows
which site an item came from beyond `course`. That is the whole trick for
"they don't have the same layout": the layouts are different, the output is
not.

`kind` meanings: `lecture` is a dated class with slides/readings; `release` is
when an assignment appeared; `due` is a deadline; `exam` is a midterm or final;
`note` is any other dated material (notation guide, probability notes).

### Registry

```python
@dataclass(frozen=True)
class CourseSite:
    course: str                      # "CPSC 340"
    home: str
    pages: tuple[str, ...]           # absolute URLs to fetch
    parse: Callable[[dict[str, bytes], Term], list[SiteItem]]

SITES: dict[str, CourseSite]        # keyed by course

def course_key(text: str) -> str | None
```

`course_key` normalises three spellings to one key:

- Canvas codes: `CPSC_V 340/540 101/102 2026W1` → `CPSC 340` (subject before
  `_V`, first number after it; a cross-listed `/540` maps to the same site)
- User input: `cpsc340`, `CPSC 340`, `cpsc-340` → `CPSC 340`
- Anything else → `None`

### Term and year

CPSC 340 dates have no year. `Term` carries the academic session and resolves
month-day pairs:

```python
@dataclass(frozen=True)
class Term:
    year: int      # 2026
    session: str   # "W" or "S"
    part: int      # 1 or 2

    @classmethod
    def from_code(cls, code: str) -> "Term"      # "2026W1"
    @classmethod
    def current(cls, today: date) -> "Term"      # Sep–Dec: W1; Jan–Apr: prior year's W2; May–Jun: S1; Jul–Aug: S2
    def start(self) -> date                      # W1: Sep 1; W2: Jan 1 next year; S1: May 1; S2: Jul 1
```

`dates.resolve(month, day, term)` returns the date in `term.start().year`,
rolling to the next year only if that would land more than 31 days before the
term start (a W2 term whose page lists "Dec 20" for a pre-term event). Full
dates ("2026-10-2", "October 6, 2026") never consult the term.

`ubc_whats_due` gets the term from the Canvas course code. `ubc_course_schedule`
has no Canvas call, so it takes an optional `term="2026W1"` and defaults to
`Term.current(today)`.

### Fetching

`SiteFetcher.get(url) -> bytes`. Returns raw bytes so BeautifulSoup can honour
each page's own charset declaration (CPSC 424 is Latin-1 and its server sends
no charset header, so decoding as UTF-8 would corrupt it). Non-2xx and network
errors raise `ServiceUnreachable`, reused from the auth package because it
already means "the remote end is the problem, not you". Timeout 15 s. No
cookies are ever attached. Pages are small and static; no cache.

Each `CourseSite.pages` is fetched concurrently with `asyncio.gather`; a
failure of any one page fails that site, never the others.

### Parsers

Each is a pure function `parse(pages: dict[str, bytes], term: Term) ->
list[SiteItem]`, keyed by URL, so a test hands it fixture bytes and nothing
else. Each raises `SiteLayoutChanged` when its anchor structure is missing.

**cs340.** Anchor: the table whose header row contains "Date". For each row,
cells are assigned by document order and links/text are attributed to the
*nearest* enclosing `td` (`html.own_links`, `html.own_text`) so the unclosed
slide cells do not swallow the columns after them. Then:

- Date cell "Sep 9" → `resolve`. A row whose date cell is not a month-day
  (the "Final | TBD" row) becomes an `exam` with `date=None` and detail "TBD".
- Slides cell with a link → `lecture`, title from the link text, links =
  slides link plus every readings-cell link. "No Class: …" text → `note`.
- Homework cell: text matching `Assignment N due` → `due` titled
  "Assignment N"; links whose text starts with "Assignment N" → one `release`
  titled "Assignment N" carrying all its links; remaining links → `note`, one
  per link.
- After the pass, each `due` item is given the links of the `release` with the
  same title, so "what's due" can hand back the PDF.

**cs424.** Pages: home, `assn_index.html`, `slide_index.html`. Anchor: a `<ul>`
on the assignments page containing "Assignment". Each `<li>`: title from
`Assignment \d+`, date from `\(due (\d{4}-\d{1,2}-\d{1,2})\)`, link if the
title is an anchor → `due`. Comments are ignored by BeautifulSoup's text
extraction, which is what keeps last year's commented-out entries out. Home
page: the Administrative table row labelled "Midterms" → one `exam` per
`Month D, YYYY` in the value cell, titled "Midterm 1", "Midterm 2", detail
"(Tentative)" if that word is present. Slide index: each "Slides NN : Title"
link → `lecture`, `date=None`, title "Slides NN: Title".

**stat302.** Pages: `pages/schedule.html`, `pages/modules.html`. Anchor: the
table whose headers include "Date" and "Assessments". Each row:

- Date "Friday, Sep 11" → strip the weekday, `resolve`.
- Topic non-empty → `lecture`, detail "Chapter …" from the Chapter cell,
  links = the modules-page links for the same class number (`Lecture N`).
- Assessments non-empty: "Midterm N (…)" → `exam`; otherwise → `due` with the
  title up to the first "(" and the parenthetical as detail.
- Empty topic and empty assessments (holidays) → skipped.

### Tools

Both are plain async functions in `sites/tools.py` taking a fetcher, so tests
inject a fake.

**`ubc_course_schedule(course, kind=None, term=None)`** → `list[dict]`.
Everything the course's site says, sorted by date with undated items last.
`kind` filters to one of the five kinds. An unknown course returns a sentence
naming the supported ones. No sign-in: the site is public.

**`ubc_whats_due(days=14, full=False)`** → `dict`:

```python
{"items": [...], "unavailable": ["CPSC 424: fetch failed (503)"]}
```

The Canvas half is the existing `canvas.tools.whats_due`, unchanged. The site
half is `sites.tools.deadlines(fetcher, courses)` over the sites whose course
key appears in the user's **active Canvas courses** — a student not enrolled in
CPSC 340 never sees its deadlines, and the term for each site comes from the
matching Canvas code. It returns `due` and `exam` items whose date falls
within `[today, today + days]` in `America/Vancouver`.

Rows from both halves share one shape: `source` ("canvas" | "site"),
`course`, `kind`, `assignment`, `due_at`, `submitted`, `url`. Site rows carry
`due_at` as a bare date (`"2026-10-05"`) because the site gives no time, and
`submitted=None` because the site cannot know. Sorting uses a key that treats a
bare date as 23:59 Vancouver time that day, so a date-only deadline sorts after
a Canvas 11:59 PM one on the same day only by a minute and never jumps a day.

A site that fails to fetch or parse is named in `unavailable`; it is never
silently dropped. A Canvas failure propagates as today.

## Error handling

- `SiteLayoutChanged(course, url)` — parser anchor missing. Message: "The
  CPSC 340 site's layout has changed: no schedule table found at <url>."
- `UnknownCourse` — no site for that course key. Message lists supported keys.
- `ServiceUnreachable` — reused; carries the status or the network error.

Tool wrappers in `server.py` catch `SiteError` and `UbcAuthError` and return
the message as a sentence, never a traceback.

## Testing

**Layer 1 — pure helpers.** `dates.resolve` and each full-date pattern;
`course_key` for every spelling above; `Term.current` at the four boundaries;
`html.own_links` on a deliberately unclosed `<td>`.

**Layer 2 — parsers against committed fixtures.** For each site: the count of
each kind, and a handful of specific items asserted in full (CPSC 340:
Assignment 1 release on Sep 9 with two links, Assignment 1 due on Sep 21
carrying those same links, the "Final TBD" exam; CPSC 424: Assignment 2 due
2026-10-02 with no link, both midterms; STAT 302: Checkpoint 1 on Sep 25 with
detail, Midterm 1 on Oct 16, the Oct 12 holiday absent). Plus a mangled
fixture for each that must raise `SiteLayoutChanged`.

**Layer 3 — fetcher via `httpx.MockTransport`.** Bytes returned unchanged;
500 and connection errors → `ServiceUnreachable`; no `Cookie` header sent.

**Layer 4 — tools with a fake fetcher.** `schedule`: sort order, `kind`
filter, unknown course. `deadlines`: only enrolled courses fetched, window
applied in Vancouver time, exams included, one failing site reported in
`unavailable` while the others survive.

**Layer 5 — digest.** Canvas and site rows interleave by date, share the row
shape, and `full=True` still works for the Canvas rows.

**Layer 6 — live.** `tests/sites/test_live_sites.py`, marked `live`, fetches
each real site and asserts the parser returns at least one `due` or `exam`.
These need no sign-in and no Duo, only the network, so they share the
`UBC_LIVE_TESTS=1` gate without the human-in-the-loop caveat.

## Alternatives considered

**A recipe language plus a generic engine.** Each site as config: table
selector, date column, deadline regex. The three real sites already defeat it —
one is a list not a table, one puts release and deadline in the same column on
different rows, one puts exams and checkpoints in the same column. The config
grammar would grow a feature per quirk and be a worse Python.

**Return page text and let the model parse it.** No per-site code, but no
structured output, so nothing to merge into one what's-due list.

## Out of scope

- Caching. Pages are under 30 KB and served statically.
- Piazza, Gradescope, PrairieLearn. Authenticated, different problem.
- Any course whose site is not in the registry. Adding one is a parser module,
  a registry entry, and a fixture; this spec is the pattern.
- Automatic term detection from the page. `Term.current` plus the Canvas code
  cover the real cases.
