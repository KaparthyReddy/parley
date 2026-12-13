# Parley

Voice AI interviewer that survives tangents.

Most voice-AI demos let the LLM improvise the whole call, so they drift, skip questions and invent answers. Parley splits the job: a deterministic planner owns the interview, the LLM only understands and phrases.

## What's different

- **Planner owns the flow.** Question order, probes, time budget and skips are plain code. Every interview is consistent and auditable.
- **Tangents are handled, not fought.** Candidates can go off-topic or ask questions. Parley answers from a recruiter-supplied fact sheet, then returns to the question.
- **Parking lot.** Anything not in the fact sheet is never guessed. It is logged for the recruiter.
- **Rubric-driven probes.** Follow-ups target only the rubric points the candidate has not covered.
- **Time-aware.** Optional questions are dropped automatically when the interview runs long.
- **Natural turn-taking.** Barge-in, patient endpointing that waits longer after long answers, and recovery when a pause was not the end of the answer.
- **Evidence report.** Transcript, rubric coverage with the candidate's own words as evidence, parked questions, latency.
- **Discloses it is an AI.** Always.

## Free stack

| Layer | Default |
| --- | --- |
| STT | Groq Whisper (free tier) |
| LLM | Groq Llama (free tier) |
| TTS | edge-tts |
| Server | FastAPI + WebSockets |
| Client | Browser (Chrome, Edge, Safari) |

Providers are pluggable, so local models can replace any layer.

## Setup

```
git clone https://github.com/KaparthyReddy/parley.git
cd parley
python -m venv .venv
pip install -r requirements.txt
pytest -q
```

Activate the virtual environment before installing:

- macOS/Linux: `source .venv/bin/activate`
- Windows PowerShell: `.venv\Scripts\Activate.ps1`

Copy `.env.example` to `.env` and add a free Groq API key from console.groq.com.

## Run

Text mode:

```
python scripts/text_chat.py --debug
```

Voice mode:

```
python -m parley.main
```

Open http://127.0.0.1:8000, click Start, allow the microphone. Use headphones.

Add `--mock` to either command to run with no API key and no network. Mock mode shows the flow but produces no audible speech.

## Interview scripts

Interviews are YAML files in `interviews/`: persona, intro and outro, time budget, fact sheet, and questions with rubrics. Point `INTERVIEW_FILE` in `.env` at another script to use it.

## Reports

Each interview writes a JSON and a Markdown report to `reports/`.

## Load test

Start the server with `python -m parley.main --mock`, then:

```
python scripts/load_test.py --clients 30 --turns 3
```

## Docs

- `docs/ARCHITECTURE.md`
- `docs/ROADMAP.md`

## Honest limits

- The free tiers have rate limits, so high-volume real calls need paid providers or local models. The server design is stateless per session and capped per process.
- The prototype is browser-based. Phone calls need a paid telephony carrier.

## License

MIT
