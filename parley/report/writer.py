from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from ..dialogue.planner import Planner
from ..dialogue.script import InterviewScript, Question
from ..dialogue.transcript import Turn


@dataclass
class Evidence:
    question_id: str
    point: str
    quote: str


def _percentile(values: Sequence[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def _status(question: Question, planner: Planner) -> str:
    state = planner.state
    if question.id in state.declined:
        return "declined"
    if question.id in state.skipped_time:
        return "skipped_time"
    if question.id not in state.asked:
        return "not_reached"
    if not question.rubric:
        return "asked"
    if not planner.uncovered(question):
        return "covered"
    return "partial" if state.covered.get(question.id) else "no_evidence"


def build_report(
    script: InterviewScript,
    planner: Planner,
    turns: Sequence[Turn],
    evidence: Sequence[Evidence],
    ttfa_ms: Sequence[int],
    *,
    status: str,
    session_id: str,
    started_at: datetime,
    ended_at: datetime | None = None,
) -> dict:
    ended_at = ended_at or datetime.now(timezone.utc)
    by_question: dict[str, list[Evidence]] = {}
    for item in evidence:
        by_question.setdefault(item.question_id, []).append(item)

    questions = []
    for question in script.questions:
        covered = planner.state.covered.get(question.id, set())
        questions.append(
            {
                "id": question.id,
                "text": question.text,
                "optional": question.optional,
                "status": _status(question, planner),
                "covered": [p for p in question.rubric if p in covered],
                "uncovered": planner.uncovered(question),
                "evidence": [
                    {"point": e.point, "quote": e.quote[:300]}
                    for e in by_question.get(question.id, [])
                ],
            }
        )

    values = list(ttfa_ms)
    return {
        "meta": {
            "session_id": session_id,
            "title": script.title,
            "company": script.company,
            "role": script.role,
            "status": status,
            "started_at": started_at.isoformat(),
            "ended_at": ended_at.isoformat(),
            "duration_seconds": round((ended_at - started_at).total_seconds(), 1),
        },
        "questions": questions,
        "parked_questions": [asdict(p) for p in planner.state.parked],
        "tangents": planner.state.tangents,
        "metrics": {
            "candidate_turns": sum(1 for t in turns if t.speaker == "candidate"),
            "ttfa_ms": {
                "count": len(values),
                "avg": int(round(sum(values) / len(values))) if values else 0,
                "p95": _percentile(values, 95),
                "values": values,
            },
        },
        "transcript": [{"speaker": t.speaker, "text": t.text} for t in turns],
    }


def render_markdown(report: dict) -> str:
    meta = report["meta"]
    latency = report["metrics"]["ttfa_ms"]
    lines = [
        f"# {meta['title']}",
        "",
        f"- Company: {meta['company']}",
        f"- Role: {meta['role']}",
        f"- Status: {meta['status']}",
        f"- Started: {meta['started_at']}",
        f"- Duration: {meta['duration_seconds']}s",
        f"- Session: {meta['session_id']}",
        "",
        "## Rubric coverage",
        "",
    ]
    for question in report["questions"]:
        lines.append(f"### {question['id']} ({question['status']})")
        lines.append("")
        lines.append(question["text"])
        lines.append("")
        for point in question["covered"]:
            lines.append(f"- [x] {point}")
        for point in question["uncovered"]:
            lines.append(f"- [ ] {point}")
        if question["evidence"]:
            lines.append("")
            for item in question["evidence"]:
                quote = item["quote"].replace("\n", " ")
                lines.append(f"> **{item['point']}**: {quote}")
        lines.append("")

    lines.append("## Parked for recruiter")
    lines.append("")
    if report["parked_questions"]:
        for item in report["parked_questions"]:
            lines.append(f"- {item['text']} (asked during {item['during']})")
    else:
        lines.append("None.")
    lines.append("")
    lines.append(f"Off-topic tangents: {report['tangents']}")
    lines.append("")
    lines.append("## Latency")
    lines.append("")
    lines.append(
        f"Time to first audio after end of turn: avg {latency['avg']} ms, "
        f"p95 {latency['p95']} ms over {latency['count']} turns."
    )
    lines.append("")
    lines.append("## Transcript")
    lines.append("")
    for turn in report["transcript"]:
        lines.append(f"**{turn['speaker'].capitalize()}:** {turn['text']}")
        lines.append("")
    return "\n".join(lines)


def write_report(report: dict, directory: str | Path) -> tuple[Path, Path]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    meta = report["meta"]
    stamp = (
        meta["started_at"][:19].replace("-", "").replace(":", "").replace("T", "-")
    )
    base = f"interview-{stamp}-{meta['session_id'][:8]}"
    json_path = target / f"{base}.json"
    md_path = target / f"{base}.md"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path
