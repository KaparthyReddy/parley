# Roadmap

## Done

- Deterministic planner with rubric-driven probes, time budget, detour handling and parking lot
- Grounded fact answers from a recruiter-supplied fact sheet
- Text-mode and browser voice modes
- Barge-in, false-endpoint recovery, adaptive endpointing
- Evidence-backed JSON and Markdown reports
- Mock providers and load test

## Next

- Playback acknowledgements from the client, so the transcript records only what was actually heard
- Streaming STT to cut a full round trip from every turn
- Speculative understanding on partial transcripts
- Short backchannels during long answers
- Local provider set (faster-whisper, Ollama, Piper) for a fully offline mode
- Dockerfile and a hosted demo

## Product

- Telephony transport (SIP or a carrier webhook). Carriers are paid, so this stays behind a transport interface.
- Recruiter dashboard: upload a script, run interviews, review reports
- Candidate consent and recording disclosure flow
- Webhook or ATS export of reports
- Multi-language scripts and voices
- Auditing of rubric scoring for consistency across candidates
