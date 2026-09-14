from ubc_mcp.canvas import shape


def test_strip_html_removes_markup_and_collapses_space():
    html = "<p>Read <strong>chapter 4</strong>.</p>\n<p>Quiz Friday.</p>"
    assert shape.strip_html(html) == "Read chapter 4. Quiz Friday."


def test_strip_html_tolerates_none_and_empty():
    assert shape.strip_html(None) == ""
    assert shape.strip_html("") == ""


def test_strip_html_leaves_plain_text_alone():
    assert shape.strip_html("no markup here") == "no markup here"


def test_course_keeps_only_the_useful_fields():
    raw = {
        "id": 12345,
        "name": "Introduction to Computer Systems",
        "course_code": "CPSC_V 213",
        "term": {"id": 9, "name": "2026W1"},
        "workflow_state": "available",
        "uuid": "should-not-appear",
        "calendar": {"ics": "https://example/x.ics"},
    }
    assert shape.course(raw) == {
        "id": 12345,
        "course_code": "CPSC_V 213",
        "name": "Introduction to Computer Systems",
        "term": "2026W1",
    }


def test_course_tolerates_a_missing_term():
    """Canvas omits keys rather than nulling them."""
    got = shape.course({"id": 1, "name": "N", "course_code": "C"})
    assert got["term"] is None


def test_assignment_reports_submission_state_from_the_included_submission():
    raw = {
        "id": 55,
        "name": "Lab 3",
        "due_at": "2026-09-20T06:59:00Z",
        "points_possible": 10.0,
        "html_url": "https://canvas.ubc.ca/courses/1/assignments/55",
        "description": "<p>lots of html</p>",
        "submission": {"submitted_at": "2026-09-19T22:10:00Z", "score": 9.5},
    }
    assert shape.assignment(raw) == {
        "id": 55,
        "name": "Lab 3",
        "due_at": "2026-09-20T06:59:00Z",
        "points_possible": 10.0,
        "submitted": True,
        "score": 9.5,
        "url": "https://canvas.ubc.ca/courses/1/assignments/55",
    }


def test_assignment_is_unsubmitted_when_submission_is_absent():
    got = shape.assignment({"id": 1, "name": "A", "due_at": None})
    assert got["submitted"] is False
    assert got["score"] is None


def test_assignment_is_unsubmitted_when_submitted_at_is_null():
    got = shape.assignment(
        {"id": 1, "name": "A", "submission": {"submitted_at": None, "score": None}}
    )
    assert got["submitted"] is False


def test_course_grade_pulls_the_computed_score_out_of_the_enrollment():
    raw = {
        "course_id": 12345,
        "type": "StudentEnrollment",
        "grades": {
            "current_score": 87.4,
            "current_grade": "A-",
            "final_score": 74.1,
            "unposted_current_score": 88.0,
        },
    }
    assert shape.course_grade(raw) == {
        "course_id": 12345,
        "current_score": 87.4,
        "current_grade": "A-",
    }


def test_course_grade_tolerates_an_enrollment_with_no_grades_block():
    got = shape.course_grade({"course_id": 1})
    assert got == {"course_id": 1, "current_score": None, "current_grade": None}


def test_course_grade_tolerates_a_grades_block_with_only_an_html_url():
    """A real shape from Canvas: a former/completed course's enrollment carries
    a `grades` object that holds only `html_url`, with none of the score keys.
    shape.course_grade must read the scores as absent, not raise — this is the
    case the live Canvas test hit on the '[Former Version]' course."""
    raw = {"course_id": 2, "grades": {"html_url": "https://canvas.ubc.ca/x"}}
    assert shape.course_grade(raw) == {
        "course_id": 2, "current_score": None, "current_grade": None,
    }


def test_announcement_strips_html_from_the_message():
    raw = {
        "id": 3,
        "title": "Midterm room change",
        "posted_at": "2026-09-08T17:00:00Z",
        "user_name": "Prof Ada",
        "message": "<p>We are in <em>Hebb 100</em>.</p>",
        "context_code": "course_12345",
    }
    assert shape.announcement(raw) == {
        "id": 3,
        "title": "Midterm room change",
        "posted_at": "2026-09-08T17:00:00Z",
        "author": "Prof Ada",
        "message": "We are in Hebb 100.",
        "course_id": 12345,
    }


def test_announcement_survives_a_context_code_that_is_not_a_course():
    got = shape.announcement({"id": 1, "context_code": "group_9"})
    assert got["course_id"] is None


def test_module_lists_item_titles_and_types():
    raw = {
        "id": 8,
        "name": "Week 2 — Caching",
        "state": "started",
        "position": 2,
        "items": [
            {"title": "Lecture 4 slides", "type": "File", "id": 1},
            {"title": "Quiz 2", "type": "Quiz", "id": 2},
        ],
    }
    assert shape.module(raw) == {
        "id": 8,
        "name": "Week 2 — Caching",
        "state": "started",
        "items": [
            {"title": "Lecture 4 slides", "type": "File"},
            {"title": "Quiz 2", "type": "Quiz"},
        ],
    }


def test_module_tolerates_missing_items():
    assert shape.module({"id": 1, "name": "M"})["items"] == []


def test_apply_returns_the_untouched_object_when_full():
    raw = {"id": 1, "name": "N", "course_code": "C", "uuid": "kept-when-full"}
    assert shape.apply(shape.course, raw, full=True) is raw
    assert "uuid" not in shape.apply(shape.course, raw, full=False)
