import random
from pathlib import Path

from parley.dialogue.planner import Action, ActionType
from parley.dialogue.responder import Responder
from parley.dialogue.script import load_script
from parley.providers.mock import MockLLM

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


async def collect(generator):
    return [item async for item in generator]


def make():
    script = load_script(SAMPLE)
    return script, Responder(MockLLM(), script, rng=random.Random(0))


async def test_no_input_lines_escalate():
    script, responder = make()
    question = script.questions[0]
    first = await collect(
        responder.respond(Action(ActionType.NO_INPUT, question=question, attempt=1))
    )
    second = await collect(
        responder.respond(Action(ActionType.NO_INPUT, question=question, attempt=2))
    )
    assert len(first) == 1 and "didn't catch anything" in first[0]
    assert len(second) == 1 and "still can't hear you" in second[0]


async def test_tech_help_points_at_the_microphone():
    script, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.TECH_HELP, question=script.questions[0]))
    )
    assert len(out) == 1 and "microphone" in out[0]


async def test_silent_skip_promises_to_return_to_the_question():
    script, responder = make()
    nxt = script.questions[1]
    action = Action(ActionType.ACK_SKIP, question=nxt, note="silent")
    out = await collect(responder.respond(action))
    assert "come back to that question at the end" in out[0]
    assert out[-1] == nxt.text


async def test_revisit_introduces_the_question_again():
    script, responder = make()
    question = script.questions[0]
    first = await collect(
        responder.respond(Action(ActionType.REVISIT, question=question, note="first"))
    )
    nxt = await collect(
        responder.respond(Action(ActionType.REVISIT, question=question, note="next"))
    )
    assert "Before we wrap up" in first[0] and first[-1] == question.text
    assert "go back to" in nxt[0] and nxt[-1] == question.text


async def test_time_up_adds_a_closing_line_before_the_outro():
    script, responder = make()
    out = await collect(responder.respond(Action(ActionType.WRAP_UP, note="time_up")))
    assert "end of our time" in out[0]
    assert out[-1] == " ".join(script.outro.split())
    assert len(out) == 2
