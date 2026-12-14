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
    return script.questions[0], Responder(MockLLM(), script, rng=random.Random(0))


async def test_no_input_lines_escalate():
    question, responder = make()
    first = await collect(
        responder.respond(Action(ActionType.NO_INPUT, question=question, attempt=1))
    )
    second = await collect(
        responder.respond(Action(ActionType.NO_INPUT, question=question, attempt=2))
    )
    assert len(first) == 1 and "didn't catch anything" in first[0]
    assert len(second) == 1 and "still can't hear you" in second[0]


async def test_tech_help_points_at_the_microphone():
    question, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.TECH_HELP, question=question))
    )
    assert len(out) == 1 and "microphone" in out[0]


async def test_abandon_line_ends_the_interview():
    question, responder = make()
    out = await collect(responder.respond(Action(ActionType.ABANDON)))
    assert len(out) == 1 and "end the interview here" in out[0]
