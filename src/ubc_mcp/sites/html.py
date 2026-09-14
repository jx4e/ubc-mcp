"""BeautifulSoup helpers that survive sloppy markup.

CPSC 340's schedule never closes its slide cells, so under html.parser every
later cell in the row nests inside the slide cell. `own_text` and `own_links`
attribute a string or anchor to the *nearest* enclosing cell, which gives the
right answer for well-formed and unclosed tables alike.
"""

from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, Tag

from .model import Link

CELL = ["td", "th"]


def soup(content: bytes) -> BeautifulSoup:
    """Bytes in, so BeautifulSoup honours the page's own charset declaration
    (CPSC 424 is Latin-1 with no charset header)."""
    return BeautifulSoup(content, "html.parser")


def _collapse(text: str) -> str:
    return " ".join(text.split())


def own_text(cell: Tag) -> str:
    parts = []
    for string in cell.find_all(string=True):
        if isinstance(string, Comment):
            continue
        if string.find_parent(CELL) is not cell:
            continue
        parts.append(str(string))
    return _collapse(" ".join(parts))


def own_links(cell: Tag, base_url: str) -> list[Link]:
    out = []
    for anchor in cell.find_all("a", href=True):
        if anchor.find_parent(CELL) is not cell:
            continue
        out.append(Link(_collapse(anchor.get_text(" ", strip=True)), urljoin(base_url, anchor["href"])))
    return out


def table_by_headers(doc: BeautifulSoup, *required: str) -> tuple[Tag, list[str]] | None:
    """The first table whose header row mentions every `required` word.
    Returns the table and its lowercased header texts, in column order."""
    for table in doc.find_all("table"):
        first = table.find("tr")
        if first is None:
            continue
        headers = [own_text(c).lower() for c in first.find_all(CELL)]
        if all(any(word.lower() in h for h in headers) for word in required):
            return table, headers
    return None


def rows(table: Tag) -> list[list[Tag]]:
    """Data rows as cells in document order, header row skipped."""
    out = []
    for tr in table.find_all("tr")[1:]:
        cells = tr.find_all(CELL)
        if cells:
            out.append(cells)
    return out


def column(headers: list[str], name: str) -> int | None:
    for index, header in enumerate(headers):
        if name.lower() in header:
            return index
    return None
