# Architecture

## Principle

The LLM never controls the interview. A deterministic planner owns flow. The LLM does two narrow jobs: label what the candidate just said, and phrase the next thing to say.

## Components

- `audio/`: frame VAD and a turn detector. Emits speech start, speech end (with PCM), and discarded blips.
- `providers/`: STT, LLM and TTS behind small protocols. Groq and edge-tts by default, mocks for tests and load tests.
- `dialogue/script.py`: the interview definition (persona, fact sheet, questions, rubrics, time budget).
- `dialogue/understanding.py`: one fast LLM call per candidate turn returning an intent, covered rubric points and a fact topic. Output is validated against the script, so invented rubric points or topics are discarded. Any failure defaults to "answer".
- `dialogue/planner.py`: pure state machine. Takes an `Understanding`, returns an `Action`. No I/O, fully unit tested with a fake clock.
- `dialogue/responder.py`: turns an `Action` into spoken sentences. Question text is always spoken verbatim from the script. The LLM only writes acknowledgements, rephrasings, follow-up probes and fact answers.
- `session.py`: one `InterviewSession` per connection. Wires audio, STT, understanding, planner, responder and TTS together.
- `report/`: JSON and Markdown report with rubric coverage, evidence quotes, parked questions, latency and transcript.
- `main.py`: FastAPI app, `/ws` for audio and events, static web client.

## Turn lifecycle

1. The browser streams 16 kHz mono PCM over the WebSocket.
2. The turn detector ends a turn after 800 ms of silence, or 1200 ms once the candidate has spoken for 6 s or more.
3. STT transcribes the buffered turn. Known filler hallucinations on very short audio are dropped.
4. Understanding labels the turn.
5. The planner picks an action: ask, probe, answer a fact, park, redirect, clarify, repeat, hold, skip, wrap up.
6. The responder streams sentences. Each sentence is synthesized and sent as soon as it is ready.

## Tangents and grounding

- `ask_fact` with a topic in the fact sheet: answered from that fact only, then the current question is re-asked.
- `ask_fact` with no matching topic: never answered from model knowledge. It is parked for the recruiter and the interview continues.
- `tangent`: brief redirect to the current question.
- More than two detours in a row: the question is parked and the interview redirects.

## Time budget

Optional questions are skipped when the remaining time cannot cover them plus every mandatory question after them. Probes are only used while time remains for the mandatory questions still ahead.

## Barge-in and false endpoints

- Speech start during agent speech or thinking cancels the agent task. The client flushes its playback queue on the `user_speaking` event.
- If speech resumes while a turn is being processed, the pending turn is cancelled and its audio is carried into the next turn, so a thinking pause is not treated as a full answer.

## Latency

The reported metric is server-side time from end of candidate turn (after endpointing) to the first synthesized sentence being ready. It excludes the endpointing wait and network and decode time on the client.

## Scaling model

Sessions are independent asyncio tasks with no shared mutable state, so capacity scales with processes and machines behind a WebSocket-aware load balancer. A per-process cap (`MAX_SESSIONS`, default 50) rejects excess connections. The practical limit on the free stack is provider rate limits, not the server. `scripts/load_test.py` exercises the server with mock providers.

## Swapping providers

Implement the `STT`, `LLM` or `TTS` protocol in `providers/base.py` and construct it in `main.py`. Local options (faster-whisper, Ollama, Piper) fit the same protocols.
