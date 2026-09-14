from ubc_mcp.sites import html
from ubc_mcp.sites.model import Link

UNCLOSED = b"""
<table>
<tr><th>Date</th><th>Slides</th><th>Homework</th></tr>
<tr><td>Sep 9</td><td> <a href="slides/L1.pdf">Intro</a>
<td> <a href="https://x/a1.pdf">Assignment 1 (pdf)</a><br> Assignment 0 due </td>
</td></tr>
</table>
"""


def _row():
    doc = html.soup(UNCLOSED)
    table, headers = html.table_by_headers(doc, "Date", "Homework")
    return headers, html.rows(table)[0]


def test_cells_are_found_in_document_order_despite_nesting():
    headers, cells = _row()
    assert headers == ["date", "slides", "homework"]
    assert [html.own_text(c) for c in cells] == ["Sep 9", "Intro", "Assignment 1 (pdf) Assignment 0 due"]


def test_own_links_attributes_a_link_to_its_nearest_cell_and_absolutises():
    _, cells = _row()
    assert html.own_links(cells[1], "https://site/~c/") == [Link("Intro", "https://site/~c/slides/L1.pdf")]
    assert html.own_links(cells[2], "https://site/~c/") == [Link("Assignment 1 (pdf)", "https://x/a1.pdf")]


def test_own_text_skips_comments():
    doc = html.soup(b"<table><tr><td>A<!-- hidden --> B</td></tr></table>")
    cell = doc.find("td")
    assert html.own_text(cell) == "A B"


def test_table_by_headers_returns_none_when_missing():
    doc = html.soup(b"<table><tr><th>Name</th></tr></table>")
    assert html.table_by_headers(doc, "Date") is None


def test_column_finds_a_header_by_substring():
    assert html.column(["class #", "date", "assessments"], "class") == 0
    assert html.column(["class #", "date"], "topic") is None
