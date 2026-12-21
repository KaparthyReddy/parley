import json

import pytest

from parley.services import drives, interviews, slots, users
from parley.web.routes import room
from tests.helpers import make_drive, make_interview, published_interview

QUESTION = {
    "text": "Describe a hard bug you fixed?",
    "expected_answer": "",
    "rubric": "cause\nfix",
    "difficulty": "hard",
    "think_seconds": "",
    "est_seconds": "120",
    "weight": "1",
    "optional": "",
    "max_probes": "1",
}

INTERVIEW = {
    "title": "SDE-1 Round 1",
    "role_title": "Software Engineer",
    "round_no": "1",
    "scope": "session",
    "day": "",
    "duration": "",
    "question_count": "",
    "retries_max": "3",
    "think_policy": "difficulty",
    "think_fixed": "",
    "interviewer_name": "Alex",
    "persona": "",
    "intro": "",
    "outro": "",
}

WINDOW = {"window_start": "2030-01-07T09:00", "window_end": "2030-01-07T17:00"}


def read_until(ws, predicate, limit=100):
    events = []
    for _ in range(limit):
        message = ws.receive()
        text = message.get("text")
        if text is None:
            continue
        event = json.loads(text)
        events.append(event)
        if predicate(event):
            break
    return events


def is_mic_open(event):
    return event.get("type") == "mic" and event.get("open")


def seed_drive(web, **over):
    with web.app.state.db.session() as s:
        admin = users.get_by_email(s, "admin@example.com")
        return make_drive(s, admin, **over).id


def seed(web, *, publish=True, questions=2, **over):
    with web.app.state.db.session() as s:
        admin = users.get_by_email(s, "admin@example.com")
        existing = drives.list_drives(s, admin.org_id)
        drive = existing[0].drive if existing else make_drive(s, admin)
        if publish:
            interview = published_interview(s, admin, drive, questions=questions, **over)
        else:
            interview = make_interview(s, admin, drive, **over)
        return drive.id, interview.id


def user_id(web, email):
    with web.app.state.db.session() as s:
        return users.get_by_email(s, email).id


def question_ids(web, interview_id):
    with web.app.state.db.session() as s:
        return [q.id for q in interviews.list_questions(s, interview_id)]


def question_texts(web, interview_id):
    with web.app.state.db.session() as s:
        return [q.text for q in interviews.list_questions(s, interview_id)]


def fact_ids(web, interview_id):
    with web.app.state.db.session() as s:
        return [f.id for f in interviews.list_facts(s, interview_id)]


def slot_ids(web, interview_id):
    with web.app.state.db.session() as s:
        org_id = users.get_by_email(s, "admin@example.com").org_id
        return [row.slot.id for row in slots.list_slots(s, org_id, interview_id)]


def test_a_session_can_be_created_edited_and_deleted(web):
    web.login()
    created = web.post(
        "/admin/sessions",
        {
            "name": "SDE-1",
            "kind": "main",
            "starts_on": "2030-01-07",
            "ends_on": "2030-01-09",
            "default_duration": "15",
            "notes": "",
        },
    )
    assert created.status_code == 303
    location = created.headers["location"]
    assert location.endswith("?ok=created")
    detail = location.split("?")[0]
    assert "SDE-1" in web.client.get(detail).text

    saved = web.post(
        detail,
        {
            "name": "SDE-1 January",
            "kind": "main",
            "starts_on": "2030-01-07",
            "ends_on": "2030-01-12",
            "default_duration": "",
            "notes": "",
        },
    )
    assert saved.status_code == 303
    assert saved.headers["location"].endswith("?ok=saved")
    assert "SDE-1 January" in web.client.get("/admin/sessions").text

    deleted = web.post(detail + "/delete")
    assert deleted.status_code == 303
    assert deleted.headers["location"] == "/admin/sessions?ok=deleted"
    assert web.client.get(detail).status_code == 404


def test_session_form_errors_are_shown(web):
    web.login()
    base = {
        "name": "SDE-1",
        "kind": "main",
        "starts_on": "2030-01-07",
        "ends_on": "2030-01-09",
        "default_duration": "",
        "notes": "",
    }
    bad = web.post("/admin/sessions", {**base, "starts_on": "2030-01-09", "ends_on": "2030-01-07"})
    assert bad.status_code == 400
    assert "end date must be on or after" in bad.text.lower()
    assert web.post("/admin/sessions", base).status_code == 303
    duplicate = web.post("/admin/sessions", base)
    assert duplicate.status_code == 400
    assert "already exists" in duplicate.text.lower()


def test_unknown_ids_give_a_404(web):
    web.login()
    for path in (
        "/admin/sessions/999",
        "/admin/interviews/999",
        "/admin/interviews/999/questions",
        "/admin/interviews/999/schedule",
    ):
        assert web.client.get(path).status_code == 404, path


def test_a_session_with_interviews_cannot_be_deleted(web):
    web.login()
    drive_id, _interview_id = seed(web, publish=False)
    response = web.post(f"/admin/sessions/{drive_id}/delete")
    assert response.status_code == 400
    assert "Delete its interviews first." in response.text


def test_creating_an_interview(web):
    web.login()
    drive_id = seed_drive(web)
    page = web.client.get(f"/admin/interviews/new?session={drive_id}")
    assert page.status_code == 200
    assert "SDE-1" in page.text
    created = web.post("/admin/interviews/new", {**INTERVIEW, "drive_id": str(drive_id)})
    assert created.status_code == 303
    assert created.headers["location"].endswith("/questions?ok=created")
    listing = web.client.get("/admin/interviews").text
    assert "SDE-1 Round 1" in listing
    invalid = web.post(
        "/admin/interviews/new", {**INTERVIEW, "drive_id": str(drive_id), "title": ""}
    )
    assert invalid.status_code == 400
    assert "Title is required" in invalid.text


def test_creating_an_interview_needs_a_session(web):
    web.login()
    page = web.client.get("/admin/interviews/new")
    assert page.status_code == 200
    assert "You need a session first" in page.text


def test_settings_can_be_updated_while_drafting(web):
    web.login()
    _drive, interview_id = seed(web, publish=False)
    base = f"/admin/interviews/{interview_id}"
    saved = web.post(base, {**INTERVIEW, "title": "Renamed round", "duration": "30"})
    assert saved.status_code == 303
    assert saved.headers["location"] == base + "?ok=saved"
    page = web.client.get(base)
    assert "Renamed round" in page.text
    invalid = web.post(base, {**INTERVIEW, "duration": "999"})
    assert invalid.status_code == 400
    assert "Duration must be between" in invalid.text


def test_questions_can_be_edited_moved_and_deleted(web):
    web.login()
    _drive, interview_id = seed(web, publish=False)
    base = f"/admin/interviews/{interview_id}"
    added = web.post(base + "/questions", {**QUESTION, "text": "First question?"})
    assert added.status_code == 303
    assert added.headers["location"] == base + "/questions?ok=saved"
    web.post(base + "/questions", {**QUESTION, "text": "Second question?"})
    first, second = question_ids(web, interview_id)
    assert "First question?" in web.client.get(base + "/questions").text

    moved = web.post(f"{base}/questions/{first}/move", {"direction": "down"})
    assert moved.status_code == 303
    assert question_texts(web, interview_id) == ["Second question?", "First question?"]

    saved = web.post(
        f"{base}/questions/{second}", {**QUESTION, "text": "Second, reworded?"}
    )
    assert saved.status_code == 303
    assert question_texts(web, interview_id) == ["Second, reworded?", "First question?"]

    removed = web.post(f"{base}/questions/{first}/delete")
    assert removed.status_code == 303
    assert question_texts(web, interview_id) == ["Second, reworded?"]


def test_question_and_fact_errors_are_shown(web):
    web.login()
    _drive, interview_id = seed(web, publish=False)
    base = f"/admin/interviews/{interview_id}"
    empty = web.post(base + "/questions", {**QUESTION, "text": ""})
    assert empty.status_code == 400
    assert "Question is required." in empty.text
    web.post(base + "/facts", {"topic": "work location", "answer": "Hybrid."})
    duplicate = web.post(base + "/facts", {"topic": "Work Location", "answer": "x"})
    assert duplicate.status_code == 400
    assert "already has an answer" in duplicate.text


def test_facts_can_be_added_and_removed(web):
    web.login()
    _drive, interview_id = seed(web, publish=False)
    base = f"/admin/interviews/{interview_id}"
    added = web.post(
        base + "/facts", {"topic": "work location", "answer": "Hybrid, three days a week."}
    )
    assert added.status_code == 303
    page = web.client.get(base + "/questions").text
    assert "work location" in page and "Hybrid, three days a week." in page
    (fact_id,) = fact_ids(web, interview_id)
    removed = web.post(f"{base}/facts/{fact_id}/delete")
    assert removed.status_code == 303
    assert fact_ids(web, interview_id) == []


def test_publishing_locks_the_interview(web):
    web.login()
    _drive, interview_id = seed(web, publish=False)
    base = f"/admin/interviews/{interview_id}"
    empty = web.post(base + "/publish")
    assert empty.status_code == 400
    assert "Add at least one question" in empty.text

    web.post(base + "/questions", QUESTION)
    published = web.post(base + "/publish")
    assert published.status_code == 303
    assert published.headers["location"] == base + "?ok=published"
    assert "Preview as a candidate" in web.client.get(base).text

    locked = web.post(base + "/questions", QUESTION)
    assert locked.status_code == 400
    assert "Unpublish the interview to edit it." in locked.text

    unpublished = web.post(base + "/unpublish")
    assert unpublished.status_code == 303
    assert unpublished.headers["location"] == base + "?ok=unpublished"
    assert web.post(base + "/questions", QUESTION).status_code == 303


def test_interviews_can_be_deleted_only_as_drafts(web):
    web.login()
    _drive, published_id = seed(web)
    blocked = web.post(f"/admin/interviews/{published_id}/delete")
    assert blocked.status_code == 400
    assert "Unpublish the interview before deleting it." in blocked.text
    _drive, draft_id = seed(web, publish=False)
    done = web.post(f"/admin/interviews/{draft_id}/delete")
    assert done.status_code == 303
    assert done.headers["location"] == "/admin/interviews?ok=deleted"
    assert web.client.get(f"/admin/interviews/{draft_id}").status_code == 404


def test_scheduling_candidates(web):
    web.login()
    _drive, interview_id = seed(web)
    ian = user_id(web, "ian@example.com")
    eve = user_id(web, "eve@example.com")
    base = f"/admin/interviews/{interview_id}"
    page = web.client.get(base + "/schedule")
    assert "Schedule candidates" in page.text
    assert "Ian" in page.text

    done = web.post(
        base + "/schedule",
        {**WINDOW, "candidate_ids": [str(ian)], "evaluator_ids": [str(eve)]},
    )
    assert done.status_code == 200
    assert "Scheduled 1 candidate." in done.text
    assert "ian@example.com" in done.text
    assert len(slot_ids(web, interview_id)) == 1

    again = web.post(base + "/schedule", {**WINDOW, "candidate_ids": [str(ian)]})
    assert again.status_code == 200
    assert "already scheduled" in again.text
    assert "Scheduled 0 candidates." in again.text


def test_scheduling_errors(web):
    web.login()
    _drive, interview_id = seed(web)
    ian = user_id(web, "ian@example.com")
    base = f"/admin/interviews/{interview_id}"
    nobody = web.post(base + "/schedule", WINDOW)
    assert nobody.status_code == 400
    assert "Choose at least one candidate." in nobody.text
    outside = web.post(
        base + "/schedule",
        {
            "window_start": "2030-02-01T09:00",
            "window_end": "2030-02-01T17:00",
            "candidate_ids": [str(ian)],
        },
    )
    assert outside.status_code == 400
    assert "session dates" in outside.text

    _drive, draft_id = seed(web, publish=False)
    draft_page = web.client.get(f"/admin/interviews/{draft_id}/schedule")
    assert "Publish this interview" in draft_page.text
    refused = web.post(
        f"/admin/interviews/{draft_id}/schedule", {**WINDOW, "candidate_ids": [str(ian)]}
    )
    assert refused.status_code == 400
    assert "Publish the interview before scheduling" in refused.text


def test_slots_can_be_rescheduled_assigned_and_cancelled(web):
    web.login()
    _drive, interview_id = seed(web)
    base = f"/admin/interviews/{interview_id}"
    ian = user_id(web, "ian@example.com")
    eve = user_id(web, "eve@example.com")
    web.post(base + "/schedule", {**WINDOW, "candidate_ids": [str(ian)]})
    (slot_id,) = slot_ids(web, interview_id)

    moved = web.post(
        f"{base}/slots/{slot_id}/window",
        {"window_start": "2030-01-08T10:00", "window_end": "2030-01-08T12:00"},
    )
    assert moved.status_code == 303
    assert moved.headers["location"] == base + "/schedule?ok=rescheduled"
    bad = web.post(
        f"{base}/slots/{slot_id}/window",
        {"window_start": "2030-01-08T12:00", "window_end": "2030-01-08T10:00"},
    )
    assert bad.status_code == 400
    assert "must end after" in bad.text

    assigned = web.post(f"{base}/slots/{slot_id}/evaluators", {"evaluator_ids": [str(eve)]})
    assert assigned.status_code == 303
    assert assigned.headers["location"] == base + "/schedule?ok=assigned"

    cancelled = web.post(f"{base}/slots/{slot_id}/cancel")
    assert cancelled.status_code == 303
    assert cancelled.headers["location"] == base + "/schedule?ok=cancelled"
    again = web.post(f"{base}/slots/{slot_id}/cancel")
    assert again.status_code == 400
    assert "already cancelled" in again.text
    assert "Slot cancelled." in web.client.get(base + "/schedule?ok=cancelled").text


def test_candidates_and_evaluators_see_their_schedule(web):
    web.login()
    _drive, interview_id = seed(web)
    ian = user_id(web, "ian@example.com")
    eve = user_id(web, "eve@example.com")
    web.post(
        f"/admin/interviews/{interview_id}/schedule",
        {**WINDOW, "candidate_ids": [str(ian)], "evaluator_ids": [str(eve)]},
    )

    candidate = web.new_client()
    web.login(client=candidate, email="ian@example.com")
    home = candidate.get("/home")
    assert "SDE-1 Round 1" in home.text
    assert "SDE-1" in home.text

    reviewer = web.new_client()
    web.login(client=reviewer, email="eve@example.com")
    assigned = reviewer.get("/evaluator/assigned")
    assert assigned.status_code == 200
    assert "Ian" in assigned.text
    assert "SDE-1 Round 1" in assigned.text


@pytest.mark.parametrize("email", ["eve@example.com", "ian@example.com"])
def test_content_pages_are_admin_only(web, email):
    web.login(email=email)
    for path in (
        "/admin/sessions",
        "/admin/sessions/1",
        "/admin/interviews",
        "/admin/interviews/new",
        "/admin/interviews/1",
        "/admin/interviews/1/questions",
        "/admin/interviews/1/schedule",
    ):
        assert web.client.get(path).status_code == 403, path
    forged = web.client.post(
        "/admin/sessions", data={"name": "x", "csrf": "bad"}, follow_redirects=False
    )
    assert forged.status_code == 403


def test_content_forms_need_a_valid_token(web):
    web.login()
    drive_id = seed_drive(web)
    forged = web.client.post(
        "/admin/interviews/new",
        data={**INTERVIEW, "drive_id": str(drive_id), "csrf": "forged"},
        follow_redirects=False,
    )
    assert forged.status_code == 403
    forged_session = web.client.post(
        "/admin/sessions", data={"name": "x", "csrf": "forged"}, follow_redirects=False
    )
    assert forged_session.status_code == 403


def test_sessions_and_interviews_are_real_pages_now(web):
    web.login()
    for path in ("/admin/sessions", "/admin/interviews"):
        page = web.client.get(path)
        assert page.status_code == 200
        assert "Planned for batch" not in page.text
    assert "Planned for batch 12" in web.client.get("/admin/documents").text


def test_content_changes_are_audited(web):
    web.login()
    drive_id = seed_drive(web)
    web.post("/admin/interviews/new", {**INTERVIEW, "drive_id": str(drive_id)})
    audit = web.client.get("/admin/audit").text
    assert "drive.created" in audit
    assert "interview.created" in audit


def test_admin_can_preview_a_configured_interview(web):
    web.login()
    _drive, interview_id = seed(web, interviewer_name="Sam", title="Preview Me")
    page = web.client.get(f"/room?interview={interview_id}")
    assert page.status_code == 200
    assert web.client.cookies.get("parley_preview") == str(interview_id)

    info = web.client.get("/api/interview").json()
    assert info["title"] == "Preview Me"
    assert info["interviewer"] == "Sam"
    assert info["company"] == "Test Org"
    assert info["questions"] == 2

    with web.client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        events = read_until(ws, is_mic_open)
    assert events[0]["interviewer"] == "Sam"
    texts = [e["text"] for e in events if e["type"] == "agent_text"]
    assert texts[0].startswith("Hi, I'm Sam")
    assert texts[-1] == "Question number 1?"

    web.client.get("/room")
    assert web.client.cookies.get("parley_preview") is None
    default = web.client.get("/api/interview").json()
    assert default["title"] == "Backend Engineer Screening Interview"


def test_preview_is_for_admins_with_a_usable_interview(web):
    _drive, interview_id = seed(web)
    _drive, empty_id = seed(web, publish=False)

    web.login(email="ian@example.com")
    assert web.client.get(f"/room?interview={interview_id}").status_code == 403

    boss = web.new_client()
    web.login(client=boss)
    assert boss.get(f"/room?interview={empty_id}").status_code == 409
    assert boss.get("/room?interview=999").status_code == 404


def test_resolve_script_only_applies_for_admins(web):
    _drive, interview_id = seed(web, retries_max="2", title="Custom")
    with web.app.state.db.session() as s:
        org_id = users.get_by_email(s, "admin@example.com").org_id
        script, retries = room._resolve_script(
            web.app, s, "admin", org_id, str(interview_id)
        )
        assert (script.title, retries) == ("Custom", 2)
        plain, none = room._resolve_script(
            web.app, s, "interviewee", org_id, str(interview_id)
        )
        assert plain is web.app.state.script and none is None
        for junk in (None, "", "abc", "99999"):
            fallback, retries = room._resolve_script(web.app, s, "admin", org_id, junk)
            assert fallback is web.app.state.script
            assert retries is None
