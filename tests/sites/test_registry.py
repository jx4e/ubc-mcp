import pytest

from ubc_mcp.sites.registry import SITES, course_key


@pytest.mark.parametrize("text,expected", [
    ("CPSC_V 340/540 101/102 2026W1", "CPSC 340"),
    ("CPSC_V 424 101 2026W1", "CPSC 424"),
    ("STAT_V 302 101 2026W1", "STAT 302"),
    ("cpsc340", "CPSC 340"),
    ("CPSC 340", "CPSC 340"),
    ("cpsc-340", "CPSC 340"),
    ("stat 302 probability", "STAT 302"),
    ("[Former Version] Academic Integrity Foundations (2025)", None),
    ("WS LIBRARY CITATION TUTORIAL UBC-V", None),
    ("WS.SAP", None),
    ("", None),
])
def test_course_key_normalises_every_spelling(text, expected):
    assert course_key(text) == expected


def test_registry_has_the_three_sites_keyed_by_course():
    assert set(SITES) == {"CPSC 340", "CPSC 424", "STAT 302"}
    for key, site in SITES.items():
        assert site.course == key
        assert site.pages and all(p.startswith("https://") for p in site.pages)
        assert callable(site.parse)
