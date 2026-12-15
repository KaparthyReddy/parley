from parley.dialogue.planner import ActionType, Intent, Planner, Understanding
from parley.dialogue.script import InterviewScript, Question


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def make_planner(budget: int = 600):
    clock = FakeClock()
    script = InterviewScript(
        title="t",
        company="c",
        role="r",
        intro="hi",
        outro="bye",
        time_budget_seconds=budget,
        questions=[
            Question(id="q1", text="Q1", rubric=["a"], est_seconds=100),
            Question(id="q2", text="Q2", est_seconds=100),
            Question(id="q3", text="Q3", est_seconds=100),
        ],
    )
    planner = Planner(script, clock=clock)
    planner.start()
    return planner, clock


def answer(*points: str) -> Understanding:
    return Understanding(Intent.ANSWER, covered_points=list(points))


def test_defer_moves_on_and_remembers_the_question():
    planner, _ = make_planner()
    action = planner.defer_current()
    assert action.type is ActionType.ACK_SKIP
    assert action.note == "silent"
    assert action.question.id == "q2"
    assert planner.state.deferred == ["q1"]


def test_deferred_question_is_revisited_after_the_last_one():
    planner, _ = make_planner()
    planner.defer_current()
    assert planner.next(answer()).question.id == "q3"
    revisit = planner.next(answer())
    assert revisit.type is ActionType.REVISIT
    assert revisit.note == "first"
    assert revisit.question.id == "q1"
    assert planner.current.id == "q1"
    final = planner.next(answer("a"))
    assert final.type is ActionType.WRAP_UP
    assert planner.state.finished is True
    assert planner.state.revisited == ["q1"]
    assert planner.state.time_up is False


def test_several_deferred_questions_are_revisited_in_order():
    planner, _ = make_planner()
    planner.defer_current()
    planner.defer_current()
    first = planner.next(answer())
    assert first.type is ActionType.REVISIT
    assert first.note == "first"
    assert first.question.id == "q1"
    second = planner.next(answer("a"))
    assert second.type is ActionType.REVISIT
    assert second.note == "next"
    assert second.question.id == "q2"
    assert planner.next(answer()).type is ActionType.WRAP_UP
    assert planner.state.revisited == ["q1", "q2"]


def test_silence_during_the_revisit_records_no_response():
    planner, _ = make_planner()
    planner.defer_current()
    planner.next(answer())
    planner.next(answer())
    assert planner.current.id == "q1"
    action = planner.defer_current()
    assert action.type is ActionType.WRAP_UP
    assert planner.state.no_response == ["q1"]
    assert planner.state.deferred == ["q1"]


def test_garbled_speech_is_deferred_like_silence():
    planner, _ = make_planner()
    planner.next(Understanding(Intent.UNCLEAR))
    planner.next(Understanding(Intent.UNCLEAR))
    action = planner.next(Understanding(Intent.UNCLEAR))
    assert action.type is ActionType.ACK_SKIP
    assert action.note == "unheard"
    assert planner.state.deferred == ["q1"]
    assert planner.state.unheard == ["q1"]


def test_a_question_the_candidate_skipped_is_not_revisited():
    planner, _ = make_planner()
    planner.next(Understanding(Intent.DONT_KNOW))
    planner.next(answer())
    action = planner.next(answer())
    assert action.type is ActionType.WRAP_UP
    assert planner.state.revisited == []


def test_no_follow_up_probes_during_the_revisit():
    planner, _ = make_planner()
    planner.defer_current()
    planner.next(answer())
    planner.next(answer())
    action = planner.next(answer())
    assert action.type is ActionType.WRAP_UP


def test_running_out_of_time_wraps_up_with_a_time_up_note():
    planner, clock = make_planner()
    clock.advance(700)
    action = planner.next(answer("a"))
    assert action.type is ActionType.WRAP_UP
    assert action.note == "time_up"
    assert planner.state.time_up is True
    assert planner.state.finished is True


def test_finishing_the_last_question_late_is_not_flagged_as_time_up():
    planner, clock = make_planner()
    planner.next(answer("a"))
    planner.next(answer())
    clock.advance(700)
    action = planner.next(answer())
    assert action.type is ActionType.WRAP_UP
    assert action.note == ""
    assert planner.state.time_up is False


def test_time_up_can_be_called_directly():
    planner, _ = make_planner()
    action = planner.time_up()
    assert action.type is ActionType.WRAP_UP
    assert action.note == "time_up"
    assert planner.summary()["time_up"] is True


def test_summary_lists_deferral_fields():
    planner, _ = make_planner()
    planner.defer_current()
    summary = planner.summary()
    assert summary["deferred"] == ["q1"]
    assert summary["revisited"] == []
    assert summary["no_response"] == []
