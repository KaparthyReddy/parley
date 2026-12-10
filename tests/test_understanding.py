from pathlib import Path

from parley.dialogue.planner import Intent
from parley.dialogue.script import load_script
from parley.dialogue.transcript import Turn
from parley.dialogue.understanding import Understander
from parley.providers.mock import MockLLM

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


class BrokenLLM:
    async def complete(self, messages, **kwargs):
        raise RuntimeError("boom")

    def stream(self, messages, **kwargs):
        raise RuntimeError("boom")


class JunkLLM:
    async def complete(self, messages, **kwargs):
        return '{"intent": "nonsense", "covered_points": ["x"], "fact_topic": "y"}'


def setup():
    script = load_script(SAMPLE)
    question = script.questions[0]
    history = [Turn("interviewer", question.text)]
    return script, question, history


async def test_ask_fact_maps_topic():
    script, question, history = setup()
    understander = Understander(MockLLM(), script)
    result = await understander.understand(
        "What's the team size?", question, question.rubric, history
    )
    assert result.intent is Intent.ASK_FACT
    assert result.fact_topic == "team size"


async def test_unknown_topic_is_none():
    script, question, history = setup()
    understander = Understander(MockLLM(), script)
    result = await understander.understand(
        "What's the salary?", question, question.rubric, history
    )
    assert result.intent is Intent.ASK_FACT
    assert result.fact_topic is None


async def test_dont_know():
    script, question, history = setup()
    understander = Understander(MockLLM(), script)
    result = await understander.understand(
        "Honestly I don't know", question, question.rubric, history
    )
    assert result.intent is Intent.DONT_KNOW


async def test_short_answer_covers_matching_points():
    script, question, history = setup()
    understander = Understander(MockLLM(), script)
    result = await understander.understand(
        "My current role covers ownership of payment services",
        question,
        question.rubric,
        history,
    )
    assert result.intent is Intent.ANSWER
    assert "current or most recent role" in result.covered_points
    assert "scope of ownership" in result.covered_points


async def test_long_answer_covers_all_uncovered():
    script, question, history = setup()
    understander = Understander(MockLLM(), script)
    result = await understander.understand(
        "word " * 45, question, question.rubric, history
    )
    assert result.covered_points == question.rubric


async def test_failure_defaults_to_answer():
    script, question, history = setup()
    understander = Understander(BrokenLLM(), script)
    result = await understander.understand("hello", question, question.rubric, history)
    assert result.intent is Intent.ANSWER
    assert result.covered_points == []


async def test_junk_output_is_sanitised():
    script, question, history = setup()
    understander = Understander(JunkLLM(), script)
    result = await understander.understand("hello", question, question.rubric, history)
    assert result.intent is Intent.ANSWER
    assert result.covered_points == []
    assert result.fact_topic is None
