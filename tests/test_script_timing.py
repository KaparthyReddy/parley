from pathlib import Path

from parley.dialogue.script import Question, load_script

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


def test_explicit_listen_seconds_wins_over_difficulty():
    question = Question(id="a", text="x", difficulty="hard", listen_seconds=30)
    assert question.think_seconds == 30


def test_difficulty_sets_the_think_time():
    assert Question(id="a", text="x", difficulty="intro").think_seconds == 20
    assert Question(id="b", text="x", difficulty="easy").think_seconds == 30
    assert Question(id="c", text="x", difficulty="medium").think_seconds == 45
    assert Question(id="d", text="x", difficulty="hard").think_seconds == 90


def test_unset_think_time_falls_back_to_the_session_default():
    assert Question(id="a", text="x").think_seconds is None


def test_sample_questions_all_have_think_times():
    script = load_script(SAMPLE)
    assert all(q.think_seconds for q in script.questions)
    by_id = {q.id: q.think_seconds for q in script.questions}
    assert by_id["background"] == 20
    assert by_id["project_deep_dive"] == 90
