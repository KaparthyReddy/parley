import json

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.conftest import PASSWORD  # noqa: F401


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


def is_state(name):
    return lambda e: e.get("type") == "state" and e.get("state") == name


def is_mic_open(event):
    return event.get("type") == "mic" and event.get("open")


def test_health_is_public(web):
    assert web.client.get("/health").json() == {
        "status": "ok",
        "active_sessions": 0,
        "mock": True,
    }


def test_interview_api_requires_a_login(web):
    anonymous = web.client.get("/api/interview")
    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "Not authenticated."}
    web.login(email="ian@example.com")
    info = web.client.get("/api/interview").json()
    assert info["company"] == "Northwind Labs"
    assert info["questions"] >= 5


def test_websocket_rejects_anonymous_visitors(web):
    with pytest.raises(WebSocketDisconnect):
        with web.client.websocket_connect("/ws"):
            pass


def test_websocket_rejects_evaluators(web):
    web.login(email="eve@example.com")
    with pytest.raises(WebSocketDisconnect):
        with web.client.websocket_connect("/ws"):
            pass


def test_websocket_rejects_foreign_origins(web):
    web.login(email="ian@example.com")
    with pytest.raises(WebSocketDisconnect):
        with web.client.websocket_connect(
            "/ws", headers={"origin": "http://evil.example"}
        ):
            pass


def test_websocket_streams_the_greeting_then_opens_the_mic(web):
    web.login(email="ian@example.com")
    with web.client.websocket_connect(
        "/ws", headers={"origin": "http://testserver"}
    ) as ws:
        ws.send_text(json.dumps({"type": "start"}))
        events = read_until(ws, is_mic_open)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "ready"
    texts = [e["text"] for e in events if e["type"] == "agent_text"]
    assert texts and texts[0].startswith("Hi, I'm Alex")
    assert all("turn" in e and "audio" in e for e in events if e["type"] == "agent_text")
    assert events[-1]["timeout"] > 0


def test_admins_can_preview_the_room(web):
    web.login()
    with web.client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "start", "review": True}))
        events = read_until(ws, is_state("listening"))
    assert events[0]["type"] == "ready"
    assert events[0]["review"] is True


def test_websocket_interrupt_is_denied_when_nothing_is_playing(web):
    web.login(email="ian@example.com")
    with web.client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        read_until(ws, is_mic_open)
        ws.send_text(json.dumps({"type": "confirm"}))
        ws.send_text(json.dumps({"type": "interrupt", "progress": 0.1}))
        events = read_until(ws, lambda e: e.get("type") == "interject_end")
    assert events[-1]["result"] == "denied"


def test_websocket_choice_repeats_the_question(web):
    web.login(email="ian@example.com")
    with web.client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "start"}))
        read_until(ws, is_mic_open)
        ws.send_text(json.dumps({"type": "choose", "option": "repeat"}))
        events = read_until(ws, is_state("listening"))
    assert any(e.get("type") == "transcript" and e.get("choice") for e in events)
    assert any(e.get("type") == "prompt_cleared" for e in events)
