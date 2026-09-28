"""Piazza objects with the structure observed live on 2026-09-27
(_dev/FINDINGS.md), filled with invented text. The `followup`/`feedback`
children and `s_answer` were not seen live; their shape follows the widely
used unofficial clients and should be checked against a real post."""

NID_340 = "mtbvi1z4wdh4me"


def network(nid, course_number, term, start_date="2026-08-20T00:00:00Z", name=None):
    return {
        "id": nid,
        "name": name or f"{course_number} discussion",
        "course_number": course_number,
        "short_number": course_number.lower().replace(" ", ""),
        "term": term,
        "status": "active",
        "type": "open",
        "start_date": start_date,
        "end_date": None,
        "my_name": "Student Person",
        "profs": [{"name": "Prof Name"}],
        "folders": ["hw1", "hw2"],
        "enrollment": 400,
    }


NETWORKS = [
    network(NID_340, "CPSC_V 340/540 101/102 2026W1", "Winter Term 1 2026"),
    network("stat302nid0001", "STAT_V 302 101 2026W1", "Winter Term 1 2026"),
    network("cpsc424nid0001", "CPSC 424", "Winter Term 1 2026"),
    network("old340nid00001", "CPSC 340 101 2024W1", "Winter Term 1 2024",
            start_date="2024-08-20T00:00:00Z"),
    network("cpsc303nid0001", "CPSC_V 303 201 2025W2", "Winter Term 2 2026",
            start_date="2026-01-02T00:00:00Z"),
]


def feed_item(nr, subject, updated, *, is_new=False, pin=0, type_="question",
              tags=("hw2", "student"), folders=("hw2",), snippet="<p>Body text</p>"):
    return {
        "id": f"cid{nr:011d}", "nid": NID_340, "nr": nr, "subject": subject,
        "type": type_, "status": "active", "updated": updated, "modified": updated,
        "is_new": is_new, "pin": pin, "tags": list(tags), "folders": list(folders),
        "content_snipet": snippet, "bucket_name": "Today", "unique_views": 10,
        "log": [{"t": updated, "u": "userid00001", "n": "create"}],
        "no_answer_followup": 0, "num_favorites": 0, "score": 1.0,
    }


def post_raw():
    return {
        "id": "cid00000000066", "nr": 66, "type": "question", "status": "active",
        "created": "2026-09-20T10:00:00Z", "tags": ["hw2", "student"], "folders": ["hw2"],
        "unique_views": 71,
        "history": [
            {"anon": "stud", "uid": "userid00001", "subject": "Q3 gradient sign?",
             "created": "2026-09-20T11:00:00Z",
             "content": "<p>Is the gradient in <b>Q3</b> negated?</p><img src='x.png'>"},
            {"anon": "stud", "uid": "userid00001", "subject": "Q3 gradient",
             "created": "2026-09-20T10:00:00Z", "content": "<p>old version</p>"},
        ],
        "children": [
            {"type": "i_answer", "id": "c1", "created": "2026-09-20T12:00:00Z",
             "history": [{"anon": "no", "uid": "prof00001", "subject": "",
                          "created": "2026-09-20T12:00:00Z",
                          "content": "<p>Yes, it is negated.</p>"}],
             "children": []},
            {"type": "s_answer", "id": "c2", "created": "2026-09-20T12:30:00Z",
             "history": [{"anon": "stud", "uid": "userid00002", "subject": "",
                          "created": "2026-09-20T12:30:00Z",
                          "content": "<p>See lecture 5.</p>"}],
             "children": []},
            {"type": "followup", "id": "c3", "created": "2026-09-21T09:00:00Z",
             "uid": "userid00003", "anon": "no", "subject": "<p>What about Q4?</p>",
             "children": [
                 {"type": "feedback", "id": "c4", "created": "2026-09-21T10:00:00Z",
                  "uid": "prof00001", "subject": "<p>Same idea.</p>", "children": []},
             ]},
        ],
    }


def search_hit(nr, subject):
    return {
        "id": f"cid{nr:011d}", "nr": nr, "subject": subject, "type": "question",
        "status": "active", "updated": "2026-09-10T00:00:00Z", "tags": ["hw1"],
        "folders": ["hw1"], "content_snipet": "plain snippet",
        "highlighted_snipet": "about the <em>assignment</em> deadline",
        "log": [{"t": "2026-09-10T00:00:00Z", "u": "userid00001", "n": "create"}],
        "is_new": None,
    }
