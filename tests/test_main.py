import json

from fastapi.testclient import TestClient

from parley.main import create_app


def read_until_state(ws, state="listening", limit=60):
    events = []
    for _ in range(limit):
        message = ws.receive()
        text = message.get("text")
        if text is None:
            continue
        event = json.loads(text)
        events.append(event)
        if event.get("type") == "state" and event.get("state") == state:
            break
    return events


def test_health_and_interview_endpoints():
    with TestClient(create_app(mock=True)) as client:
        health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["mock"] is True
        info = client.get("/api/interview").json()
        assert info["company"] == "Northwind Labs"
        assert info["questions"] >= 5


def test_websocket_start_streams_greeting():
    with TestClient(create_app(mock=True)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            events = read_until_state(ws)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "ready"
    texts = [e["text"] for e in events if e["type"] == "agent_text"]
    assert texts and texts[0].startswith("Hi, I'm Alex")
