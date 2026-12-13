from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parley.config import load_settings  # noqa: E402
from parley.providers.llm_groq import GROQ_BASE_URL, is_chat_model  # noqa: E402


async def main(probe: bool) -> None:
    settings = load_settings()
    key = settings.require_groq_key()
    async with httpx.AsyncClient(
        base_url=GROQ_BASE_URL,
        headers={"Authorization": f"Bearer {key}"},
        timeout=20,
    ) as client:
        response = await client.get("/models")
        if response.status_code != 200:
            print(f"models request failed: {response.status_code} {response.text[:300]}")
            return
        models = sorted(response.json().get("data", []), key=lambda item: item["id"])
        for item in models:
            model_id = item["id"]
            line = model_id
            if probe and is_chat_model(model_id):
                reply = await client.post(
                    "/chat/completions",
                    json={
                        "model": model_id,
                        "messages": [{"role": "user", "content": "hi"}],
                        "max_tokens": 1,
                    },
                )
                if reply.status_code == 200:
                    line += "  OK"
                else:
                    line += f"  {reply.status_code} {reply.text[:80]}"
            print(line)
    print()
    print(f"LLM_MODEL={settings.llm_model}")
    print(f"LLM_FAST_MODEL={settings.llm_fast_model}")
    print(f"STT_MODEL={settings.stt_model}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    asyncio.run(main(parser.parse_args().probe))
