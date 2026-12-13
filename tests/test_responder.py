import random
from pathlib import Path

from parley.dialogue.planner import Action, ActionType
from parley.dialogue.responder import Responder, _sentences
from parley.dialogue.script import load_script
from parley.providers.mock import MockLLM

SAMPLE = (
    Path(__file__).resolve().parent.parent
    / "interviews"
    / "sample_backend_engineer.yaml"
)


class SlowLLM:
    async def complete(self, messages, **kwargs):
        import asyncio

        await asyncio.sleep(5)
        return "never"

    def stream(self, messages, **kwargs):
        raise RuntimeError("unused")


async def collect(generator):
    return [item async for item in generator]


def make():
    script = load_script(SAMPLE)
    responder = Responder(MockLLM(), script, rng=random.Random(0))
    return script, script.questions[0], responder


async def test_greet_yields_intro_then_question():
    script, question, responder = make()
    out = await collect(responder.respond(Action(ActionType.GREET, question=question)))
    assert out[0].startswith("Hi, I'm Alex")
    assert out[-1] == question.text


async def test_ask_ends_with_question_verbatim():
    script, question, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.ASK, question=question), candidate_text="ok")
    )
    assert len(out) == 2
    assert out[-1] == question.text


async def test_fact_answer_is_grounded_and_resumes():
    script, question, responder = make()
    fact = script.fact("work location")
    action = Action(ActionType.ANSWER_FACT, question=question, fact=fact, resume=True)
    out = await collect(responder.respond(action, candidate_text="Is it remote?"))
    assert any("hybrid" in s.lower() for s in out)
    assert out[-1] == question.text


async def test_park_flags_recruiter_and_resumes():
    script, question, responder = make()
    action = Action(ActionType.PARK, question=question, resume=True)
    out = await collect(responder.respond(action, candidate_text="Salary?"))
    assert len(out) == 3
    assert "recruiter" in out[0]
    assert out[-1] == question.text


async def test_probe_targets_uncovered_points():
    script, question, responder = make()
    action = Action(ActionType.PROBE, question=question, uncovered=["scope of ownership"])
    out = await collect(responder.respond(action, candidate_text="I built stuff"))
    assert any("scope of ownership" in s for s in out)


async def test_wrap_up_yields_outro():
    script, question, responder = make()
    out = await collect(responder.respond(Action(ActionType.WRAP_UP)))
    assert out == [" ".join(script.outro.split())]


async def test_slow_ack_falls_back():
    script = load_script(SAMPLE)
    responder = Responder(SlowLLM(), script, ack_timeout=0.05, rng=random.Random(0))
    text = await responder._ack("I built a payments service in Python last year")
    assert text in {
        "Thanks for sharing that.",
        "Got it.",
        "Okay, thank you.",
        "Understood.",
    }


async def test_sentence_splitter():
    async def chunks():
        for piece in ["Hello the", "re. How are ", "you? Fine"]:
            yield piece

    out = await collect(_sentences(chunks()))
    assert out == ["Hello there.", "How are you?", "Fine"]


async def test_didnt_catch_does_not_repeat_the_question():
    script, question, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.DIDNT_CATCH, question=question, attempt=1))
    )
    assert len(out) == 1
    assert out[0] != question.text


async def test_second_didnt_catch_mentions_microphone():
    script, question, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.DIDNT_CATCH, question=question, attempt=2))
    )
    assert "microphone" in out[0]


async def test_refuse_then_resumes_question():
    script, question, responder = make()
    out = await collect(
        responder.respond(Action(ActionType.REFUSE, question=question, resume=True))
    )
    assert len(out) == 2
    assert out[-1] == question.text


async def test_end_early_needs_no_question():
    script, question, responder = make()
    out = await collect(responder.respond(Action(ActionType.END_EARLY)))
    assert len(out) == 1
    assert "end the interview" in out[0]


async def test_unheard_skip_line_is_honest():
    script, question, responder = make()
    nxt = script.questions[1]
    action = Action(ActionType.ACK_SKIP, question=nxt, note="unheard")
    out = await collect(responder.respond(action))
    assert "trouble hearing" in out[0]
    assert out[-1] == nxt.text
