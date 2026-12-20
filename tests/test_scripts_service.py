import pytest

from parley.db.models import Org
from parley.dialogue.planner import ActionType, Planner
from parley.services import interviews, scripts
from parley.services.errors import NotFound
from tests.helpers import add_question, make_drive, make_interview


def test_script_is_compiled_from_the_database(s, org, admin):
    drive = make_drive(s, admin, default_duration="20")
    interview = make_interview(
        s,
        admin,
        drive,
        title="SDE-1 Round 1",
        role_title="Backend Engineer",
        interviewer_name="Sam",
    )
    add_question(
        s,
        admin,
        interview,
        text="Intro question?",
        difficulty="intro",
        rubric="role\nstack",
        est_seconds="60",
    )
    add_question(
        s,
        admin,
        interview,
        text="Hard question?",
        difficulty="hard",
        think_seconds="120",
        optional="on",
        max_probes="2",
    )
    interviews.add_fact(
        s, actor=admin, interview_id=interview.id, topic="team size", answer="Eight engineers."
    )
    script, loaded = scripts.load_script(s, org.id, interview.id)
    assert loaded.id == interview.id
    assert script.title == "SDE-1 Round 1"
    assert script.company == "Test Org"
    assert script.role == "Backend Engineer"
    assert script.interviewer_name == "Sam"
    assert script.time_budget_seconds == 20 * 60
    first, second = script.questions
    assert (first.id, second.id) == ("q1", "q2")
    assert first.rubric == ["role", "stack"]
    assert first.difficulty == "intro"
    assert first.think_seconds == 20
    assert second.listen_seconds == 120
    assert second.think_seconds == 120
    assert second.optional is True
    assert second.max_probes == 2
    assert [(f.topic, f.answer) for f in script.facts] == [
        ("team size", "Eight engineers.")
    ]
    assert "Sam" in script.intro
    assert "Test Org" in script.intro
    assert "Backend Engineer" in script.intro
    assert "20 minutes" in script.intro
    assert "{name}" not in script.intro


def test_only_the_decided_number_of_questions_is_compiled(s, org, admin):
    drive = make_drive(s, admin, default_duration="10")
    interview = make_interview(s, admin, drive)
    for number in range(4):
        add_question(s, admin, interview, text=f"Q{number}?", est_seconds="300")
    script, _ = scripts.load_script(s, org.id, interview.id)
    assert [q.text for q in script.questions] == ["Q0?"]
    interview.question_count = 3
    script, _ = scripts.load_script(s, org.id, interview.id)
    assert [q.text for q in script.questions] == ["Q0?", "Q1?", "Q2?"]


def test_think_time_follows_difficulty_by_default(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    add_question(s, admin, interview, text="Easy start?", difficulty="intro")
    add_question(s, admin, interview, text="Middle?", difficulty="medium")
    script, _ = scripts.load_script(s, org.id, interview.id)
    assert [q.think_seconds for q in script.questions] == [20, 45]


def test_fixed_think_time_applies_unless_a_question_overrides_it(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(
        s, admin, drive, think_policy="fixed", think_fixed="40"
    )
    add_question(s, admin, interview, text="Plain?", difficulty="hard")
    add_question(s, admin, interview, text="Override?", think_seconds="90")
    script, _ = scripts.load_script(s, org.id, interview.id)
    assert [q.think_seconds for q in script.questions] == [40, 90]


def test_only_known_placeholders_are_filled(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(
        s,
        admin,
        drive,
        interviewer_name="Sam",
        intro="Hello {unknown}, I'm {name} for {role} at {company}, {minutes} min.",
        outro="Bye from {name}.",
    )
    add_question(s, admin, interview)
    script, _ = scripts.load_script(s, org.id, interview.id)
    assert script.intro == (
        "Hello {unknown}, I'm Sam for Software Engineer at Test Org, 15 min."
    )
    assert script.outro == "Bye from Sam."


def test_an_interview_without_questions_cannot_be_compiled(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    with pytest.raises(ValueError):
        scripts.load_script(s, org.id, interview.id)


def test_other_organisations_cannot_compile(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    add_question(s, admin, interview)
    other = Org(name="Other", slug="other")
    s.add(other)
    s.flush()
    with pytest.raises(NotFound):
        scripts.load_script(s, other.id, interview.id)


def test_a_compiled_script_drives_the_planner(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    add_question(s, admin, interview, text="Opening question?")
    script, _ = scripts.load_script(s, org.id, interview.id)
    action = Planner(script).start()
    assert action.type is ActionType.GREET
    assert action.question.text == "Opening question?"
