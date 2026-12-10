# Parley

Voice AI interviewer that survives tangents.

Most voice-AI demos let the LLM improvise the whole call, so they drift, skip questions and invent answers. Parley splits the job: a deterministic planner owns the interview, the LLM only understands and phrases.

## What's different

- **Planner owns the flow.** Question order, probes, time budget and skips are plain code. Every interview is consistent and auditable.
- **Tangents are handled, not fought.** Candidates can go off-topic or ask questions. Parley answers from a recruiter-supplied fact sheet, then returns to the question.
- **Parking lot.** Anything not in the fact sheet is never guessed. It is logged for the recruiter.
- **Rubric-driven probes.** Follow-ups target only the rubric points the candidate has not covered.
- **Time-aware.** Optional questions are dropped automatically when the interview runs long.
- **Evidence report.** Transcript, rubric coverage, parked questions, skipped questions.
- **Discloses it is an AI.** Always.

## Free stack

| Layer | Default |
| --- | --- |
| STT | Groq Whisper (free tier) |
| LLM | Groq Llama (free tier) |
| TTS | edge-tts |
| Server | FastAPI + WebSockets |
| Client | Browser |

Providers are pluggable, so local models (Ollama, faster-whisper, Piper) can replace any layer.

## Interview scripts

Interviews are YAML files in `interviews/`: persona, intro/outro, time budget, fact sheet, and questions with rubrics. See `interviews/sample_backend_engineer.yaml`.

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

## Status

Early prototype. Planner and script loader are done. Providers, audio pipeline and web client are in progress.

## License

MIT
