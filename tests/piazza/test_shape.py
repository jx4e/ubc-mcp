from ubc_mcp.piazza import shape

from .fixtures import NETWORKS, NID_340, feed_item, post_raw, search_hit


def test_network_keeps_id_course_name_term_only():
    assert shape.network(NETWORKS[0]) == {
        "id": NID_340,
        "course": "CPSC_V 340/540 101/102 2026W1",
        "name": "CPSC_V 340/540 101/102 2026W1 discussion",
        "term": "Winter Term 1 2026",
    }


def test_feed_item_is_trimmed_with_text_snippet_and_url():
    raw = feed_item(12, "HW2 due date?", "2026-09-25T08:00:00Z", is_new=True, pin=1)
    assert shape.feed_item(raw, NID_340) == {
        "number": 12,
        "subject": "HW2 due date?",
        "type": "question",
        "updated": "2026-09-25T08:00:00Z",
        "unread": True,
        "pinned": True,
        "tags": ["hw2", "student"],
        "folders": ["hw2"],
        "snippet": "Body text",
        "url": f"https://piazza.com/class/{NID_340}/post/12",
    }


def test_feed_item_carries_no_user_ids():
    shaped = shape.feed_item(feed_item(1, "s", "2026-09-25T08:00:00Z"), NID_340)
    assert "userid00001" not in str(shaped)


def test_post_uses_latest_history_and_splits_answers_and_followups():
    got = shape.post(post_raw(), NID_340)
    assert got == {
        "number": 66,
        "subject": "Q3 gradient sign?",
        "type": "question",
        "created": "2026-09-20T10:00:00Z",
        "tags": ["hw2", "student"],
        "folders": ["hw2"],
        "body": "Is the gradient in Q3 negated?",
        "instructor_answer": "Yes, it is negated.",
        "student_answer": "See lecture 5.",
        "followups": [
            {"text": "What about Q4?", "created": "2026-09-21T09:00:00Z",
             "replies": ["Same idea."]},
        ],
        "url": f"https://piazza.com/class/{NID_340}/post/66",
    }


def test_post_without_answers_reports_none():
    raw = post_raw()
    raw["children"] = []
    got = shape.post(raw, NID_340)
    assert got["instructor_answer"] is None
    assert got["student_answer"] is None
    assert got["followups"] == []


def test_post_carries_no_user_ids():
    assert "userid" not in str(shape.post(post_raw(), NID_340))
    assert "prof00001" not in str(shape.post(post_raw(), NID_340))


def test_search_hit_prefers_the_highlighted_snippet_as_text():
    got = shape.search_hit(search_hit(66, "Assignment deadline"), NID_340)
    assert got["snippet"] == "about the assignment deadline"
    assert got["number"] == 66
    assert got["url"] == f"https://piazza.com/class/{NID_340}/post/66"
    assert "userid" not in str(got)
