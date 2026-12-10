from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parley.config import load_settings
from parley.dialogue.planner import Planner
from parley.dialogue.responder import Responder
from parley.dialogue.script import load_script
from parley.dialogue.transcript import Turn
from parley.dialogue.understanding import Understander
from parley.providers.mock import MockLLM


async def run(args: argparse.Namespace) -> None:
    settings = load_settings()
    script = load_script(Path(args.script) if args.script else settings.interview_path)

    if args.mock:
        llm = MockLLM()
    else:
        from parley.providers.llm_groq import GroqLLM

        llm = GroqLLM(settings)

    planner = Planner(script)
    understander = Understander(llm, script)
    responder = Responder(llm, script)
    name = script.interviewer_name
    history: list[Turn] = []
    candidate_text = ""
    action = planner.start()

    try:
        while True:
            spoken: list[str] = []
            async for sentence in responder.respond(
                action, candidate_text=candidate_text, history=history
            ):
                spoken.append(sentence)
                print(f"{name}> {sentence}")
            history.append(Turn("interviewer", " ".join(spoken)))
            if planner.state.finished:
                break

            candidate_text = ""
            while not candidate_text:
                candidate_text = (await asyncio.to_thread(input, "you> ")).strip()
            history.append(Turn("candidate", candidate_text))

            question = planner.current
            understanding = await understander.understand(
                candidate_text, question, planner.uncovered(question), history
            )
            if args.debug:
                print(
                    f"  [intent={understanding.intent.value} "
                    f"covered={understanding.covered_points} "
                    f"fact_topic={understanding.fact_topic}]"
                )
            action = planner.next(understanding)
            if args.debug:
                print(f"  [action={action.type.value}]")
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        aclose = getattr(llm, "aclose", None)
        if aclose is not None:
            await aclose()

    print(json.dumps(planner.summary(), indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", default=None)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--debug", action="store_true")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
