import itertools
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from parley.db.models import Slot
from parley.db.models_runs import Attempt
from parley.services import consents, users
from tests.conftest import PASSWORD
from tests.helpers import make_drive, published_interview, schedule_candidate

counter = itertools.count(1)


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M")


def seed_slot(web, *, start_min=-5, end_min=60, **over):
    now = datetime.now(timezone.utc)
    today = now.date()
    with web.app.state.db.session() as s:
        admin = users.get_by_email(s, "admin@example.com")
        drive = make_drive(
            s,
            admin,
            name=f"Session {next(counter)}",
            starts_on=(today - timedelta(days=2)).isoformat(),
            ends_on=(today + timedelta(days=2)).isoformat(),
        )
        interview = published_interview(s, admin, drive, questions=2, **over)
        ian = users.get_by_email(s, "ian@example.com")
        slot = schedule_candidate(
            s,
            admin,
            interview,
            ian,
            stamp(now + timedelta(minutes=start_min)),
            stamp(now + timedelta(minutes=end_min)),
        )
        return interview.id, slot.id


def begin_attempt(web, slot_id, client=None):
    response = web.post(f"/interview/{slot_id}/start", {"consent": "on"}, client=client)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("attempt=")[1])


def attempt_state(web, attempt_id):
    with web.app.state.db.session() as s:
        attempt = s.get(Attempt, attempt_id)
        slot = s.get(Slot, attempt.slot_id)
        return attempt.started_at, attempt.end_reason, slot.status


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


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


def test_home_offers_the_right_action_for_each_window(web):
    seed_slot(web, start_min=-5, end_min=60)
    seed_slot(web, start_min=10, end_min=70)
    seed_slot(web, start_min=120, end_min=180)
    web.login(email="ian@example.com")
    page = web.client.get("/home").text
    assert "Join now" in page
    assert "Check your device" in page
    assert "Opens " in page
    assert '<span class="badge">soon</span>' not in page


def test_the_precheck_page_for_an_open_window(web):
    _interview, slot_id = seed_slot(web, retries_max="2")
    web.login(email="ian@example.com")
    page = web.client.get(f"/interview/{slot_id}")
    assert page.status_code == 200
    assert "Setting things up" in page.text
    assert "Start interview" in page.text
    assert 'name="consent"' in page.text
    assert "retry up to 2 times" in page.text
    assert "/static/js/precheck.js" in page.text


def test_the_precheck_page_explains_instant_sending_without_retries(web):
    _interview, slot_id = seed_slot(web, retries_max="0")
    web.login(email="ian@example.com")
    page = web.client.get(f"/interview/{slot_id}").text
    assert "sent as soon as you finish speaking" in page


def test_early_and_missed_windows_are_explained(web):
    _interview, early = seed_slot(web, start_min=120, end_min=180)
    _interview, past = seed_slot(web, start_min=-180, end_min=-120)
    web.login(email="ian@example.com")
    assert "Not open yet" in web.client.get(f"/interview/{early}").text
    assert "window for this interview has passed" in web.client.get(f"/interview/{past}").text
    assert 'id="start-btn"' not in web.client.get(f"/interview/{past}").text


def test_only_the_candidate_can_open_their_precheck(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="eve@example.com")
    assert web.client.get(f"/interview/{slot_id}").status_code == 403
    boss = web.new_client()
    web.login(client=boss)
    assert boss.get(f"/interview/{slot_id}").status_code == 403
    with web.app.state.db.session() as s:
        org_id = users.get_by_email(s, "admin@example.com").org_id
        users.create_user(
            s,
            org_id=org_id,
            email="nina@example.com",
            name="Nina",
            role="interviewee",
            password=PASSWORD,
        )
    nina = web.new_client()
    web.login(client=nina, email="nina@example.com")
    assert nina.get(f"/interview/{slot_id}").status_code == 404
    assert (
        web.post(f"/interview/{slot_id}/start", {"consent": "on"}, client=nina).status_code
        == 404
    )


def test_starting_needs_the_notice_accepted_once(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    refused = web.post(f"/interview/{slot_id}/start", {})
    assert refused.status_code == 400
    assert "accept the notice" in refused.text
    started = web.post(f"/interview/{slot_id}/start", {"consent": "on"})
    assert started.status_code == 303
    assert started.headers["location"].startswith("/room?attempt=")
    with web.app.state.db.session() as s:
        ian = users.get_by_email(s, "ian@example.com")
        assert consents.has_consent(s, ian.id)
    again = web.post(f"/interview/{slot_id}/start", {})
    assert again.headers["location"] == started.headers["location"]
    page = web.client.get(f"/interview/{slot_id}").text
    assert "You accepted the notice" in page
    assert 'name="consent"' not in page
    assert "Rejoin interview" in page


def test_starting_before_the_window_opens_is_refused(web):
    _interview, slot_id = seed_slot(web, start_min=10, end_min=70)
    web.login(email="ian@example.com")
    page = web.client.get(f"/interview/{slot_id}").text
    assert "Setting things up" in page
    refused = web.post(f"/interview/{slot_id}/start", {"consent": "on"})
    assert refused.status_code == 400
    assert "not open yet" in refused.text


def test_start_needs_a_valid_token(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    forged = web.client.post(
        f"/interview/{slot_id}/start",
        data={"consent": "on", "csrf": "forged"},
        follow_redirects=False,
    )
    assert forged.status_code == 403


def test_the_room_requires_a_valid_attempt(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    assert web.client.get(f"/room?attempt={attempt_id}").status_code == 200
    missing = web.client.get("/room?attempt=9999", follow_redirects=False)
    assert missing.status_code == 303
    assert missing.headers["location"] == "/interviews"
    boss = web.new_client()
    web.login(client=boss)
    assert boss.get(f"/room?attempt={attempt_id}").status_code == 403


def test_the_room_page_has_the_end_confirmation(web):
    web.login(email="ian@example.com")
    page = web.client.get("/room").text
    assert 'id="endDialog"' in page
    assert "End the interview?" in page
    assert "Click Cancel to continue the interview" in page


def test_the_interview_api_follows_the_attempt(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    info = web.client.get(f"/api/interview?attempt={attempt_id}").json()
    assert info["title"] == "SDE-1 Round 1"
    assert info["interviewer"] == "Alex"
    assert info["questions"] == 2
    assert web.client.get("/api/interview?attempt=9999").status_code == 404


def test_a_finished_interview_completes_the_attempt(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    with web.client.websocket_connect(f"/ws?attempt={attempt_id}") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        events = read_until(ws, is_mic_open)
        texts = [e["text"] for e in events if e["type"] == "agent_text"]
        assert texts[-1] == "Question number 1?"
        ws.send_text(json.dumps({"type": "choose", "option": "end"}))
        read_until(ws, lambda e: e.get("type") == "ended")
    assert wait_for(lambda: attempt_state(web, attempt_id)[1] is not None)
    started, reason, slot_status = attempt_state(web, attempt_id)
    assert started is not None
    assert reason == "completed"
    assert slot_status == "completed"
    home = web.client.get("/home").text
    assert "Join now" not in home
    history_page = web.client.get("/interviews").text
    assert "Completed" in history_page
    assert "Awaiting result" in history_page


def test_ending_early_is_recorded(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    with web.client.websocket_connect(f"/ws?attempt={attempt_id}") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        read_until(ws, is_mic_open)
        ws.send_text(json.dumps({"type": "stop"}))
    assert wait_for(lambda: attempt_state(web, attempt_id)[1] is not None)
    _started, reason, slot_status = attempt_state(web, attempt_id)
    assert reason == "ended_by_candidate"
    assert slot_status == "completed"


def test_a_dropped_connection_allows_rejoining(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    first = begin_attempt(web, slot_id)
    with web.client.websocket_connect(f"/ws?attempt={first}") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        read_until(ws, is_mic_open)
    assert wait_for(lambda: attempt_state(web, first)[1] is not None)
    _started, reason, slot_status = attempt_state(web, first)
    assert reason == "disconnected"
    assert slot_status == "scheduled"
    stale = web.client.get(f"/room?attempt={first}", follow_redirects=False)
    assert stale.status_code == 303
    second = begin_attempt(web, slot_id)
    assert second != first


def test_attempt_sockets_are_private(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    boss = web.new_client()
    web.login(client=boss)
    with pytest.raises(WebSocketDisconnect):
        with boss.websocket_connect(f"/ws?attempt={attempt_id}"):
            pass
    with web.app.state.db.session() as s:
        org_id = users.get_by_email(s, "admin@example.com").org_id
        users.create_user(
            s,
            org_id=org_id,
            email="nina@example.com",
            name="Nina",
            role="interviewee",
            password=PASSWORD,
        )
    nina = web.new_client()
    web.login(client=nina, email="nina@example.com")
    with pytest.raises(WebSocketDisconnect):
        with nina.websocket_connect(f"/ws?attempt={attempt_id}"):
            pass
    for junk in ("abc", "99999"):
        with pytest.raises(WebSocketDisconnect):
            with web.client.websocket_connect(f"/ws?attempt={junk}"):
                pass


def test_an_attempt_cannot_be_open_twice(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    second = web.new_client()
    web.login(client=second, email="ian@example.com")
    with web.client.websocket_connect(f"/ws?attempt={attempt_id}") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        read_until(ws, is_mic_open)
        assert wait_for(lambda: attempt_id in web.app.state.live_attempts)
        with pytest.raises(WebSocketDisconnect):
            with second.websocket_connect(f"/ws?attempt={attempt_id}"):
                pass
        refused = web.post(f"/interview/{slot_id}/start", {}, client=second)
        assert refused.status_code == 400
        assert "another window" in refused.text


def test_review_is_decided_by_the_interview_not_the_browser(web):
    _interview, no_review = seed_slot(web, retries_max="0")
    _interview, with_review = seed_slot(web, retries_max="3")
    web.login(email="ian@example.com")
    first = begin_attempt(web, no_review)
    with web.client.websocket_connect(f"/ws?attempt={first}") as ws:
        ws.send_text(json.dumps({"type": "start", "review": True}))
        events = read_until(ws, is_mic_open)
    assert events[0]["review"] is False
    second = begin_attempt(web, with_review)
    with web.client.websocket_connect(f"/ws?attempt={second}") as ws:
        ws.send_text(json.dumps({"type": "start", "review": False}))
        events = read_until(ws, is_mic_open)
    assert events[0]["review"] is True


def test_the_thank_you_page(web):
    _interview, slot_id = seed_slot(web)
    web.login(email="ian@example.com")
    attempt_id = begin_attempt(web, slot_id)
    real = web.client.get(f"/interview/thanks?attempt={attempt_id}").text
    assert "Your interview is complete" in real
    practice = web.client.get("/interview/thanks").text
    assert "practice or preview" in practice
    boss = web.new_client()
    web.login(client=boss)
    assert "practice or preview" in boss.get("/interview/thanks").text
    eve = web.new_client()
    web.login(client=eve, email="eve@example.com")
    assert eve.get("/interview/thanks").status_code == 403


def test_practice_and_history_pages(web):
    seed_slot(web, start_min=-180, end_min=-120)
    seed_slot(web, start_min=120, end_min=180)
    web.login(email="ian@example.com")
    practice = web.client.get("/practice")
    assert practice.status_code == 200
    assert 'href="/room"' in practice.text
    page = web.client.get("/interviews").text
    assert "Missed" in page
    assert "Upcoming" in page
    boss = web.new_client()
    web.login(client=boss)
    assert boss.get("/interviews").status_code == 403
    assert boss.get("/practice").status_code == 403
