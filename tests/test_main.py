import json

from fastapi.testclient import TestClient

from parley.main import create_app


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


def test_health_and_interview_endpoints():
    with TestClient(create_app(mock=True)) as client:
        health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["mock"] is True
        info = client.get("/api/interview").json()
        assert info["company"] == "Northwind Labs"
        assert info["questions"] >= 5


def test_websocket_start_streams_greeting_then_opens_the_mic():
    with TestClient(create_app(mock=True)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            events = read_until(ws, is_mic_open)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "ready"
    texts = [e["text"] for e in events if e["type"] == "agent_text"]
    assert texts and texts[0].startswith("Hi, I'm Alex")
    assert all("turn" in e and "audio" in e for e in events if e["type"] == "agent_text")
    assert events[-1]["timeout"] > 0


def test_websocket_ready_reports_review_mode():
    with TestClient(create_app(mock=True)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "start", "review": True}))
            events = read_until(ws, is_state("listening"))
    assert events[0]["type"] == "ready"
    assert events[0]["review"] is True


def test_websocket_interrupt_is_denied_when_nothing_is_playing():
    with TestClient(create_app(mock=True)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            read_until(ws, is_mic_open)
            ws.send_text(json.dumps({"type": "confirm"}))
            ws.send_text(json.dumps({"type": "interrupt", "progress": 0.1}))
            events = read_until(ws, lambda e: e.get("type") == "interject_end")
    assert events[-1]["result"] == "denied"


def test_websocket_choice_repeats_the_question():
    with TestClient(create_app(mock=True)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            read_until(ws, is_mic_open)
            ws.send_text(json.dumps({"type": "choose", "option": "repeat"}))
            events = read_until(ws, is_state("listening"))
    assert any(e.get("type") == "transcript" and e.get("choice") for e in events)
    assert any(e.get("type") == "prompt_cleared" for e in events)
