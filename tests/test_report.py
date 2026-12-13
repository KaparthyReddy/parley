import json
from datetime import datetime, timezone
from pathlib import Path

from parley.dialogue.planner import Intent, Planner, Understanding
from parley.dialogue.script import load_script
from parley.dialogue.transcript import Turn
from parley.report.writer import (
    Evidence,
    build_report,
    render_markdown,
    write_report,
)

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


def make_report():
    script = load_script(SAMPLE)
    planner = Planner(script)
    planner.start()
    planner.next(
        Understanding(
            Intent.ANSWER, covered_points=["scope of ownership"], utterance="x"
        )
    )
    planner.next(
        Understanding(Intent.ASK_FACT, fact_topic=None, utterance="What's the salary?")
    )
    turns = [Turn("interviewer", "hi"), Turn("candidate", "I own services")]
    evidence = [Evidence("background", "scope of ownership", "I own services")]
    return build_report(
        script,
        planner,
        turns,
        evidence,
        [400, 600, 800],
        status="completed",
        session_id="abc12345xyz",
        started_at=datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc),
        ended_at=datetime(2026, 12, 11, 10, 5, 0, tzinfo=timezone.utc),
    )


def test_report_structure():
    report = make_report()
    assert report["meta"]["duration_seconds"] == 300.0
    first = report["questions"][0]
    assert first["status"] == "partial"
    assert first["covered"] == ["scope of ownership"]
    assert first["evidence"][0]["quote"] == "I own services"
    assert report["questions"][1]["status"] == "not_reached"
    assert report["parked_questions"] == [
        {"text": "What's the salary?", "during": "background"}
    ]
    assert report["metrics"]["ttfa_ms"]["avg"] == 600
    assert report["metrics"]["ttfa_ms"]["p95"] == 800
    assert report["metrics"]["candidate_turns"] == 1


def test_markdown_contains_key_sections():
    text = render_markdown(make_report())
    assert "Backend Engineer Screening Interview" in text
    assert "What's the salary?" in text
    assert "scope of ownership" in text
    assert "## Transcript" in text


def test_write_report_creates_files(tmp_path):
    json_path, md_path = write_report(make_report(), tmp_path / "out")
    assert json_path.exists() and md_path.exists()
    assert json_path.name.startswith("interview-20261211-100000-abc12345")
    assert json.loads(json_path.read_text(encoding="utf-8"))["meta"]["status"] == "completed"
