from pathlib import Path

import pytest
from pydantic import ValidationError

from parley.dialogue.script import Fact, InterviewScript, Question, load_script

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


def _base(**overrides):
    data = dict(
        title="t",
        company="c",
        role="r",
        intro="i",
        outro="o",
        questions=[Question(id="a", text="x")],
    )
    data.update(overrides)
    return data


def test_sample_loads():
    script = load_script(SAMPLE)
    assert len(script.questions) >= 5
    assert script.fact("work location") is not None
    assert script.fact("salary") is None


def test_duplicate_question_ids_rejected():
    with pytest.raises(ValidationError):
        InterviewScript(
            **_base(questions=[Question(id="a", text="x"), Question(id="a", text="y")])
        )


def test_duplicate_fact_topics_rejected():
    with pytest.raises(ValidationError):
        InterviewScript(
            **_base(
                facts=[Fact(topic="t", answer="1"), Fact(topic="t", answer="2")]
            )
        )


def test_empty_questions_rejected():
    with pytest.raises(ValidationError):
        InterviewScript(**_base(questions=[]))
