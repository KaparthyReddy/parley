from parley.dialogue.planner import ActionType, Intent, Planner, Understanding
from parley.dialogue.script import InterviewScript, Question


def make_planner() -> Planner:
    script = InterviewScript(
        title="t",
        company="c",
        role="r",
        intro="hi",
        outro="bye",
        questions=[Question(id="q1", text="Q1", rubric=["a"]), Question(id="q2", text="Q2")],
    )
    planner = Planner(script)
    planner.start()
    return planner


def test_abandon_finishes_and_flags_the_interview():
    planner = make_planner()
    action = planner.abandon()
    assert action.type is ActionType.ABANDON
    assert planner.state.finished is True
    assert planner.state.abandoned is True
    assert planner.summary()["abandoned"] is True
    assert planner.current is None


def test_nothing_continues_after_abandon():
    planner = make_planner()
    planner.abandon()
    assert planner.next(Understanding(Intent.ANSWER)).type is ActionType.WRAP_UP
