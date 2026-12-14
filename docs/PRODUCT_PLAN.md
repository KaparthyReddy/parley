# Parley Platform Plan

Updated: 2026-12-14. Status: planning plus the interview engine (done).

## 1. Product

Parley is an interview platform. An AI interviewer runs structured voice interviews. An AI scorer prepares feedback on every response. Human evaluators make every final decision. Admins configure sessions and interviews.

## 2. Principles

1. Humans decide. The AI scores and suggests. Evaluators decide. Nothing is auto-rejected.
2. Deterministic flow, AI language. Order, timing, retries and deferral are code. The LLM understands, phrases and scores.
3. Auditable. Every score traces to factors. Every action has an actor and a timestamp. Submitted evaluations are immutable.
4. Fair. Same questions, time and retry rules for everyone in a session. Content only: no accent, voice, appearance or emotion scoring.
5. Free to run. SQLite, Groq free tier, no paid services. Postgres and paid providers stay optional.
6. Private by default. Store transcripts, not audio. Consent screen, retention setting, deletion.

## 3. Roles and permissions

| Capability | Interviewee | Evaluator | Admin |
| --- | --- | --- | --- |
| Take assigned interviews, view own history and published results | yes | no | no |
| View transcripts, AI feedback, write evaluations | no | assigned or all (setting) | yes |
| Create and edit sessions, interviews, questions, documents | no | no | yes |
| Invite and manage users, assign evaluators | no | no | yes |
| Publish outcomes to candidates | no | no | yes |
| See analytics and audit log | no | own stats | yes |

## 4. Surfaces

### 4.1 Interviewee (sidebar)

- **Home**: today's interviews with Join (enabled inside the window), upcoming ones, reschedule request.
- **Setting things up** (pre-check): "Setting things up..." then mic permission, speaker test, connection check, consent, rules summary (time, retries, interrupt). Then Start.
- **Room**: the current interview page. Start button. End opens a dialog: "Are you sure? OK ends the interview and exits. Cancel continues."
- **Thank-you** page after the interview.
- **My interviews**: rows like "SDE-1 Round 1: Selected", "SDE-1 Round 2: Not selected", "Awaiting result". Outcomes appear only after an admin publishes them.
- **Practice**: unrecorded sample interview with instant tips.
- **Settings**: profile, password, language, accessibility (larger text, captions, type instead of speak).

### 4.2 Evaluator (sidebar: Review, Drafts, Submitted, Assigned, Calibration, Settings)

**Review (home)**
1. Pick a date, press OK.
2. A list of everyone interviewed that day: name, session, round, status (not started, draft, submitted). The AI verdict is hidden here to avoid anchoring.
3. Click a candidate to open the review page.

**Review page**: the transcript is a sequence of response cards. Each card has:
- The candidate's response, plus flags: retries used, deferred or revisited, low transcript confidence.
- **AI box** (read-only):
  - Stars (half-stars, 0.5 to 5) and score out of 10, always.
  - Verdict on the response, always: Considered or Ignore (with reason).
  - Factor chips: relevance, correctness, completeness, depth, clarity, retry penalty, revisit penalty.
  - A short comment, optional. Absent for short or trivial answers.
- **Evaluator box**, always present on every response, whether or not the AI commented: clickable stars, optional score, Considered/Ignore toggle, free-text comment.
- A sticky bar: Previous, Next, and "7 of 12". Scrolling works too.

**Final section** (end of the page)
- AI: final stars, score out of 10, verdict (Select or Reject), confidence, summary, strengths, concerns.
- Evaluator: verdict Pass or Fail, overall comment. Overriding the AI requires a short reason, which is stored for calibration.
- Actions: Save draft, Submit.

**Drafts**: candidate name, interview date, date opened, last edited. Actions: Edit, Submit.
**Submitted**: read-only. After submit the evaluation can never change.
**Calibration**: how often your verdicts match the AI, and where you differ.

### 4.3 Admin (sidebar)

Dashboard, **Sessions**, Interviews, Candidates, Evaluators, Documents, Question bank, Results, Analytics, Audit log, Settings.

- **Sessions**: a named recruitment window with a date range, for example SDE-1 (6 to 8 Nov), SDE-2, Remedials, Backups (waitlist). Each has a default duration and a scope: applies to the whole session, or to one day.
- **Create new interview**:
  - Title, session, round, role.
  - Duration (inherits from the session or overrides it).
  - Number of questions, optional. Default is computed from the duration.
  - Retry limit, think-time policy (by difficulty or fixed), persona, closing message.
  - Document upload (section 8). Questions generated from a document or read from a Q&A sheet, then reviewed and edited before publishing.
  - Manual questions with rubric, expected answer, difficulty, weight.
- **Candidates**: invite by link, CSV import, assign to interviews, schedule windows.
- **Evaluators**: create accounts, assign candidates, set visibility.
- **Results**: collect submitted evaluations, set the outcome, publish to candidates.

## 5. Key flows

1. Admin creates a session, then an interview with questions (manual or from a document), invites candidates, and assigns evaluators.
2. Candidate joins in the window. Pre-check, consent, room. The engine runs the interview and saves transcript and responses.
3. After each response, a background job produces AI feedback. At the end, a job produces the final AI verdict. Neither delays the interview.
4. Evaluator reviews by date, fills the evaluation, saves drafts, submits. Submit is final.
5. Admin publishes outcomes. Candidates see them under My interviews.

## 6. Data model

Every business table carries `org_id`, with a single organization in the UI for now.

- `orgs`, `users(role, email, password_hash, status)`, `auth_sessions(token_hash, expires_at)`, `invites`, `consents`.
- `drives` (shown as "Sessions" in the UI; named drives in code to avoid clashing with login sessions): name, kind (main, remedial, backup), starts_on, ends_on, duration_minutes, duration_scope (drive or day).
- `interviews`: drive_id, title, round_no, mode (manual, document, qa_sheet), duration_minutes, question_count (nullable), retries_max, settings_json, status (draft, published).
- `documents`, `document_chunks` (plus an FTS5 index), `questions` (text, expected_answer, rubric, difficulty, think_seconds, est_seconds, weight, optional, source), `facts`.
- `slots`: interview_id, candidate_id, window_start, window_end, status.
- `attempts`: slot_id, started_at, ended_at, end_reason (completed, time_up, ended_by_candidate, terminated, disconnected), metrics_json.
- `turns` (full ordered transcript) and `responses` (text, retries_used, think_ms, speech_ms, probes_used, flags: deferred, revisited, added, no_response, stt_confidence).
- `ai_feedback` (per response): stars, score_10, validity, validity_reason, comment (nullable), factors_json, model, prompt_version.
- `ai_final` (per attempt): stars, score_10, verdict, confidence, summary, strengths, concerns.
- `evaluations`: attempt_id, evaluator_id, status (draft or submitted), verdict, override_reason, overall_comment, opened_at, last_edited_at, submitted_at. Unique on (attempt, evaluator).
- `evaluation_items`: evaluation_id, response_id, stars, score_10, validity, comment.
- `outcomes` (decision, published_at), `jobs` (durable queue), `notifications`, `audit_log`.

Immutability is enforced in two places: service code, and SQLite triggers that reject any UPDATE or DELETE on `evaluations` and `evaluation_items` once the status is submitted.

## 7. AI components

1. **Interviewer** (done): planner plus LLM phrasing, fact-sheet grounding, parking lot, rubric probes, deferral and revisit, time-up wrap-up.
2. **Response scorer**: an LLM returns factor scores from 0 to 10 (relevance, correctness against the expected answer or rubric, completeness, depth, clarity) and an optional comment. Code computes the final numbers so they are auditable:
   ```
   content   = 0.25*relevance + 0.30*correctness + 0.25*completeness + 0.10*depth + 0.10*clarity
   coverage  = rubric points covered / rubric points         (from the planner)
   base      = 0.8*content + 0.2*(10*coverage)
   penalties = 0.25 per retry (max 0.75) + 1.0 if revisited + 0.2 per probe needed (max 0.4)
   score_10  = clamp(base - penalties, 0, 10)
   stars     = round(score_10 / 2 * 2) / 2                   (half stars)
   validity  = Ignore if no response, or relevance < 2, or correctness < 2; else Considered
   ```
   The comment is omitted for answers under about 12 words or intro-level questions. Stars, score and validity are always present.
3. **Final verdict**: weighted mean of score_10 over Considered responses against a pass mark (default 6.0, admin-configurable). Low confidence when within 0.5 of the mark. Includes summary, strengths, concerns.
4. **Document to questions**: section 8.
5. **Transcript confidence**: Whisper log-probabilities mark low-confidence responses, so evaluators can discount STT errors.

Prompts are versioned. A fixed regression set of responses guards against prompt changes silently shifting scores.

## 8. Documents

- Upload types: PDF, DOCX, TXT, MD, CSV. Extraction with pure-Python libraries. Limits on size and pages.
- Modes:
  1. **Reference document**: chunk into an FTS5 index. The AI generates questions, rubrics and expected answers grounded in chunks. Candidate questions and follow-ups answer only from the document or the fact sheet.
  2. **Q&A sheet**: parse question and expected-answer pairs directly. No generation.
- Admin always reviews and edits generated questions before publishing.
- Uploaded text is data, never instructions. Prompts delimit it, and the model is told to ignore any instructions inside it.
- Retrieval is keyword-based (FTS5), so no embeddings, no cost.

## 9. Scheduling and time

- Session duration scope: the whole session, or per day.
- Default question count = floor(0.85 x duration / average est_seconds). The admin can override it.
- Think time per question: intro 20 s, easy 30 s, medium 45 s, hard 90 s, or explicit. Later windows after a nudge shorten to 20 s.
- Three silent windows defer a question. Deferred questions are revisited once at the end, then marked no response.
- At the time limit the current response is finished, then the closing message plays. Never mid-sentence.

## 10. Architecture

- FastAPI. Server-rendered pages with Jinja2 and small vanilla-JS modules. No build step, no npm.
- SQLAlchemy 2 with SQLite (WAL mode). Postgres-ready. Alembic migrations.
- Auth: scrypt (standard library) password hashes. Random session tokens in HttpOnly SameSite cookies, stored hashed in the database. CSRF token on every form. Login rate limiting.
- The interview room stays a WebSocket service. Attempts, turns and responses persist as the interview runs.
- Jobs: a durable `jobs` table with an in-process async worker. AI feedback survives restarts and retries on provider errors.
- Files in `data/uploads` behind a storage interface, so S3-compatible storage can replace it.

## 11. Target repository layout

```
parley/
├── parley/
│   ├── audio/  dialogue/  providers/  report/       engine (done)
│   ├── session.py  main.py  config.py
│   ├── db/            models, engine, repositories, migrations
│   ├── auth/          passwords, sessions, csrf, permissions
│   ├── services/      drives, interviews, scheduling, attempts, scoring,
│   │                  evaluations, documents, results, notifications
│   ├── jobs/          queue, worker, handlers
│   └── web/
│       ├── routes/    auth, interviewee, evaluator, admin, room_ws, api
│       ├── templates/ base, auth, interviewee, evaluator, admin, components
│       └── static/    css, js (room, evaluator, admin)
├── interviews/        sample scripts
├── scripts/           seed, list_models, load_test
├── tests/
└── docs/
```

## 12. Security and privacy

- Role checks on every route, plus org scoping on every query.
- Consent screen before the first interview. Retention setting. Candidate can request deletion. Admin can export a candidate's data.
- No audio stored by default. If recordings are added later, they need explicit consent and a short retention.
- No facial, emotion or voice-tone analysis. No proctoring-style surveillance.
- The AI is always disclosed to the candidate. Its output is advisory.
- Uploads: type and size allow-lists, extraction in a restricted code path.
- Audit log for logins, edits, submissions, overrides, publishing.

## 13. Deployment

- Microphone access on any non-localhost address needs HTTPS.
- Free options, to be verified against current terms before choosing: an always-free cloud VM, a free container host, or a laptop exposed through a tunnel for demos.
- A Dockerfile and one-command compose file ship in the polish batch.

## 14. Testing

- Unit tests for the planner, scoring math, permissions, immutability triggers.
- Service tests against an in-memory SQLite.
- Route tests with the test client for each role.
- A scripted end-to-end run with mock providers.
- The prompt regression set for the scorer.

## 15. Roadmap

| Batch | Scope |
| --- | --- |
| 5 (now) | Silence deferral and revisit, per-question think time, graceful time-up |
| 6 | Foundation: database models, migrations, auth (login, logout, roles, invites), app shell with role sidebars, seed script |
| 7 | Admin: sessions, interviews, manual questions, candidates, scheduling, assignments |
| 8 | Interviewee app: home, setting-up screen, pre-check and consent, room with end dialog, thank-you, history |
| 9 | Persistence: attempts, turns, responses written live from the room |
| 10 | AI scorer: per-response feedback, final verdict, durable jobs, tests |
| 11 | Evaluator app: date search, review page, stars and comments, navigation, final section, drafts, submit and immutability |
| 12 | Documents: upload, extraction, FTS5, question generation, Q&A sheets, admin review UI |
| 13 | Results publishing, notifications, analytics, audit log, exports |
| 14 | Hardening, Docker, deployment guide, docs refresh, demo video |
| Later | Calibration dashboard and optional scorer fine-tune, telephony, more languages |

## 16. Feature backlog

**Interviewee**: typed-answer fallback when the mic fails, resume after disconnect, reschedule requests, calendar file for the interview, post-interview feedback survey, practice mode, language choice, captions.
**Evaluator**: panel evaluations with a consensus view, blind review (hide names), side-by-side candidate comparison, highlight and tag transcript moments, keyboard shortcuts, PDF export, calibration dashboard.
**Admin**: question bank and templates, clone an interview, bulk CSV invites, slot booking links, live monitor (who is in a room now), analytics (completion, scores by question, drop-off, latency), score-distribution fairness checks, webhooks or CSV export for recruiting systems, announcements, provider health, role management, data-retention controls.
**AI**: multilingual interviews, code or typed-answer rounds, per-session persona and tone, scorer explanations with transcript citations.

## 17. Model strategy

- Now: hosted free-tier models, prompt versioning, rubric-grounded scoring, regression set.
- Collect evaluator scores, comments and overrides as labels from day one.
- Fine-tuning is only worth considering after several hundred labeled responses, and only for the scorer (LoRA on a small open model, trained on free GPU notebooks). The goal is agreement with your evaluators, measured by mean score difference and verdict agreement. The hosted model stays as fallback.
- The interviewer's dialogue is never fine-tuned.

## 18. Decisions taken (change any of these)

- Jinja2 plus vanilla JS, not a JS framework.
- SQLite with SQLAlchemy, not Postgres, for now.
- Database-backed sessions with scrypt, not a third-party auth service.
- Half-star ratings, 0.5 to 5.
- Outcomes hidden from candidates until an admin publishes them.
- No audio recordings.
- A single organization in the UI, with `org_id` in the schema from the start.
- Deferred questions are revisited once at the end, with no choice offered to the candidate.
