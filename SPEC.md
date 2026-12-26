# Asha — Project Spec & User Stories

A zero-cost learning replica of a healthcare voice/chat scheduling agent.
Built from scratch with **fake data only**. No real patient data, no proprietary code, prompts or documents.

---

## 1. Goal

Build a conversational agent that handles a patient "call" end to end:
greet → understand the need → verify identity → book / change / cancel appointments, answer FAQs,
or hand off to staff → ask "anything else?" → loop or end the call.

Runs on a laptop (8–16 GB RAM, no GPU). The language model is hosted: it needs internet access and a free
OpenRouter account. Everything else runs locally.

## 2. Tech stack (fixed — do not substitute without asking)

| Layer | Choice |
|---|---|
| Language | Python 3.12 (pinned in `.python-version`) |
| Package manager | `uv` (fallback: `pip` + `venv`) |
| Agent orchestration | LangGraph |
| LLM | OpenRouter free models, through its OpenAI-compatible API. Model, backup models, URL and key are set in `.env`. Every model must support structured outputs. No local model. |
| Mock EHR ("mock Epic") | FastAPI + SQLite (SQLModel), FHIR-like resource names: `Patient`, `Practitioner`, `Slot`, `Appointment` |
| FAQ / RAG | ChromaDB (local, persistent) + its built-in ONNX `all-MiniLM-L6-v2` embeddings (no PyTorch) |
| UI | Browser chat window: one page of plain HTML, CSS and JavaScript, served by FastAPI. No Node, no build step. See section 9. |
| Agent API | FastAPI: `POST /chat`, `POST /chat/reset` |
| Voice (optional, phase 6) | `faster-whisper` (STT) + Piper (TTS) |
| Tests / evals | `pytest` + a scripted-conversation eval runner |
| Config | `.env` + `pydantic-settings` |
| Logging | Structured JSON logs (`structlog`), with PHI-like fields (name, DOB, phone) redacted |

## 3. Call flow (source of truth)

```mermaid
flowchart TD
A[Patient calls] --> B[Channel receives the call]
B --> C[Asha greets the patient]
C --> D{What does the patient need?}
D -->|New appointment| E[Verify patient identity]
E --> F{Which specialty?}
F -->|Primary care| G[Primary care agent]
F -->|Orthopedics| H[Orthopedics agent]
F -->|Other specialty| R[Route to the right staff team]
G --> I[Find available times]
H --> I
I --> J[Patient chooses and confirms]
J --> K[Book appointment]
D -->|Needs a person or other help| R
R --> S[Connect the patient to staff]
D -->|Change or cancel appointment| L[Verify patient identity]
L --> M[Find existing appointment]
M --> N[Confirm and make the change]
D -->|General question| O[FAQ agent answers]
K --> P[Ask if anything else is needed]
N --> P
O --> P
P -->|Yes| D
P -->|No| Q[Say goodbye and end call]
```

## 4. Project layout

```
asha/
├── CLAUDE.md                 # short guide for Claude Code (conventions, commands)
├── SPEC.md                   # this file
├── pyproject.toml
├── .python-version
├── .env.example
├── mock_epic/
│   ├── main.py               # FastAPI app
│   ├── models.py             # Patient, Practitioner, Slot, Appointment
│   ├── db.py                 # database connection
│   ├── seed.py               # fake data generator
│   └── db.sqlite             # gitignored
├── agent/
│   ├── config.py             # settings from .env
│   ├── state.py              # CallState (TypedDict / pydantic)
│   ├── graph.py              # LangGraph nodes + edges
│   ├── nodes/                # one file per node group
│   ├── tools.py              # typed tool functions calling mock_epic
│   ├── prompts.py            # short, voice-friendly prompts
│   ├── safety.py             # emergency-word detection (deterministic)
│   ├── faq_rag.py            # ChromaDB ingest + search
│   └── llm.py                # OpenRouter (OpenAI-compatible) client
├── faq/                      # 6–10 made-up FAQ .md files
├── api/
│   ├── main.py               # /chat endpoints, also serves ui/
│   ├── schemas.py            # /chat request and response models
│   └── dev.py                # starts mock Epic and the agent API together
├── ui/
│   ├── index.html
│   ├── style.css
│   ├── icons/                # icon.svg, favicon-32.png, apple-touch-icon.png, icon-512.png
│   └── chat.js
├── design/
│   └── chat-window.dc.html   # design reference (look, copy, states)
├── evals/
│   ├── scenarios.yaml        # scripted conversations + expected outcomes
│   └── run_evals.py
└── tests/
```

## 5. User stories

Each story has acceptance criteria (AC). A story is done only when its AC pass and its tests are green.

### Epic 0 — Setup

**US-0.1 Project scaffold**
As a developer, I want a runnable skeleton so that I can start building immediately.
- AC1: `uv sync` installs everything.
- AC2: `.env.example` lists every setting (LLM model, backup models, API base URL and key, mock Epic URL, Chroma path, fixed "today").
- AC3: `uv run asha-dev` starts mock Epic and the agent API, and the chat page opens at `http://localhost:8000` (a placeholder reply is fine at this stage).
- AC4: `CLAUDE.md` documents commands, conventions and the "fake data only" rule.

### Epic 1 — Mock Epic (fake EHR)

**US-1.1 Patient lookup**
As the agent, I want to find a patient by name + date of birth so that I can verify identity.
- AC1: `GET /Patient?name=&birthdate=` returns 0 or 1 match.
- AC2: Seed creates ~20 fake patients (use `Faker`, fixed seed).

**US-1.2 Available slots**
As the agent, I want to search open slots by specialty and date range.
- AC1: `GET /Slot?specialty=&start=&end=&status=free` returns up to 5 slots, earliest first.
- AC2: Seed creates slots for the next 14 days for `primary_care` and `orthopedics`, counted from `ASHA_TODAY` if set, otherwise the real date. Tests and evals always set it.
- AC3: Seed creates one fake `Practitioner` per specialty; every slot belongs to one.
- AC4: `GET /Practitioner/{id}/week?start=` returns all of that clinician's blocks for the week, open and taken, for the diary. It never says who has a taken time.

**US-1.3 Book / reschedule / cancel**
As the agent, I want to create, move and cancel appointments.
- AC1: `POST /Appointment` books a free slot; the slot becomes `busy`.
- AC2: Booking the same slot twice returns `409`. Requests accept an `Idempotency-Key` header; a repeat key returns the original result, never a duplicate booking.
- AC3: `PATCH /Appointment/{id}` reschedules (frees old slot, takes new one) atomically.
- AC4: `DELETE /Appointment/{id}` cancels and frees the slot.
- AC5: `GET /Appointment?patient=` lists a patient's upcoming appointments.

**US-1.4 Failure simulation**
As a developer, I want to simulate EHR problems so that I can test resilience.
- AC1: Env flags `MOCK_LATENCY_MS` and `MOCK_ERROR_RATE` add delay / random 503s.

### Epic 2 — Core conversation graph

**US-2.1 Call state**
As the system, I want one state object per call so that every node shares context.
- AC1: `CallState` holds: messages, intent, verified_patient_id, verification_attempts, specialty, candidate_slots, chosen_slot, target_appointment, handoff_reason, ended.
- AC2: State is serialisable to JSON (for logs and evals).

**US-2.2 Greeting**
As a patient, I want a short, friendly greeting so that I know I'm talking to the scheduling assistant.
- AC1: Greeting is at most two short sentences and 20 words, says it is automated, and asks how it can help.
- AC2: Default text: "Hi, I'm Asha, the clinic's automated assistant. How can I help today?"

**US-2.3 Intent detection**
As a patient, I want the agent to understand what I need in my own words.
- AC1: Classifies into `new_appointment | change_cancel | faq | human | unknown` using structured output (JSON schema), not free text.
- AC2: `unknown` → one clarifying question; a second `unknown` → handoff.
- AC3: Detects multiple intents in one utterance (e.g. "book a check-up and ask about parking") and queues them; handles them one after another.

**US-2.4 Identity verification**
As a clinic, I want patients verified before any appointment action so that records stay private.
- AC1: Asks for full name and date of birth; calls `find_patient`.
- AC2: Max 2 failed attempts → handoff with reason `verification_failed`.
- AC3: Verify only once per call; later intents reuse `verified_patient_id`.
- AC4: Never reveal any patient details before verification succeeds.

**US-2.5 "Anything else?" loop and goodbye**
As a patient, I want to handle several requests in one call.
- AC1: After every completed branch, the agent asks if anything else is needed.
- AC2: "Yes" / a new request → back to intent detection; "No" → goodbye and `ended=True`.
- AC3: The agent never ends the call without asking this question first (enforced in code, not only in the prompt). Handoffs and emergencies are the exceptions: they end the call directly.

**US-2.6 Placeholder handoff**
As the system, I want a basic handoff from the start so that US-2.3 and US-2.4 have somewhere to go.
- AC1: Sets `handoff_reason`, says "Connecting you to staff", and ends the call.
- AC2: US-3.4 later replaces it with the full version (summary and team name).

### Epic 3 — Branches

**US-3.1 New appointment**
As a patient, I want to book an appointment with the right specialty.
- AC1: Asks which specialty if not stated; supports `primary_care`, `orthopedics`; anything else → staff handoff.
- AC2: Primary care and orthopedics each have their own sub-agent prompt (e.g. ortho asks which body part / whether it's a new injury).
- AC3: Offers at most 3 slots, spoken naturally ("Tuesday the 5th at 10 AM").
- AC4: Reads back the chosen slot and gets an explicit "yes" before booking.
- AC5: If no slots fit, offers the next available week or handoff.
- AC6: After booking, confirms by reading the appointment back from mock Epic.
- AC7: "Held" is display only and reserves nothing in mock Epic. If booking or rescheduling returns `409`, Asha apologises and offers new times.

**US-3.2 Change or cancel**
As a patient, I want to reschedule or cancel an existing appointment.
- AC1: Lists upcoming appointments; if more than one, asks which.
- AC2: No appointments found → says so and offers to book a new one.
- AC3: Reschedule reuses the slot-search flow; cancel requires explicit confirmation.

**US-3.3 FAQ**
As a patient, I want quick answers to general questions (parking, hours, what to bring, insurance basics).
- AC1: Answers only from retrieved FAQ chunks; cites the FAQ file internally in logs.
- AC2: If retrieval score is below threshold → "I'm not sure, let me connect you with staff" (no guessing).
- AC3: Never gives medical advice; medical questions → handoff. The intent model (US-2.3) sorts these as `medical`.
- AC4: Answers are read out exactly as written in `faq/`, not reworded by a model.

**US-3.4 Human handoff**
As a patient, I want to reach a person when the agent can't help.
- AC1: Triggered by: explicit request, other specialty, failed verification, repeated `unknown`, low FAQ confidence, EHR errors after retries.
- AC2: Produces a 2–3 sentence handoff summary (who, what they want, what was already done) and tells the patient which team they are being connected to.

### Epic 4 — Safety and reliability

**US-4.1 Emergency detection**
As a clinic, I want urgent symptoms caught at any point in the call.
- AC1: A deterministic keyword/pattern check (e.g. chest pain, can't breathe, suicidal, stroke signs) runs on every patient turn before the LLM.
- AC2: On match: tell the patient to call 911 (or their local emergency number), then hand off with reason `emergency`.
- AC3: As a second check, the model that detects intent (US-2.3) also flags emergencies the patterns missed, in the same reply.

**US-4.2 Tool reliability**
As a system, I want EHR calls to be safe to retry.
- AC1: Tools use timeouts (3s) and up to 2 retries with backoff for 5xx / timeouts.
- AC2: Booking calls always send an idempotency key.
- AC3: After retries fail → apologise and hand off. If a booking, move or cancellation may have been saved, say so to the patient and in the staff summary.

**US-4.3 Logging with redaction**
As an engineer, I want traceable logs without exposing personal data.
- AC1: Every turn logs: call_id, node, intent, tool calls, latency_ms.
- AC2: Names, DOBs and phone numbers are masked in logs, including inside message text.

### Epic 5 — Evaluation

**US-5.1 Scripted eval runner**
As an engineer, I want automated tests of whole conversations so that prompt changes don't break things.
- AC1: `evals/scenarios.yaml` has ≥ 15 scenarios: happy paths for every branch, multi-intent, failed verification, no slots, no existing appointment, FAQ miss, emergency phrase, EHR errors, patient changes their mind.
- AC2: Each scenario defines patient turns + expected outcome (final intent path, booking created/cancelled, handoff reason, asked "anything else" before ending).
- AC3: `python evals/run_evals.py` prints a pass/fail table and saves JSON results.
- AC4: Optional LLM-as-judge score (1–5) for politeness and brevity.

**US-5.2 Prompt brevity check**
As a voice product, I want short agent questions so that patients don't interrupt.
- AC1: Eval flags any agent turn > 30 words. The small note counts too, because a caller would hear both.

### Epic 6 — UI and voice

**US-6.1 Conversation and diary**
As a patient, I want to talk to Asha and see the clinic diary so that I can book without learning commands.
- AC1: Matches section 9 and `design/chat-window.dc.html`: conversation on the left, clinic diary on the right.
- AC2: The conversation is a plain script (speaker name, then line). No chat bubbles. Asha's latest line is shown large; earlier lines are small above it.
- AC3: Typing, a reply button and an open time in the diary all send the same `POST /chat` request.
- AC4: The diary shows one clinician's week. Open times are yellow and can be selected only while Asha is asking for a time.
- AC5: The chosen time shows as "Held for you" (dashed outline), then "Your visit" (solid black) once booked. A cancelled visit disappears.
- AC6: Taken times are plain grey. Never show who has them.
- AC7: On an emergency, the whole conversation side turns red and booking stops.
- AC8: While waiting, show "One moment." If the API fails, show a short error with a "Try again" button.
- AC9: At 390 px wide the conversation comes first and the diary sits below it. Works by keyboard alone; new lines are announced to screen readers.
- AC10: The browser tab shows the Asha icon from `ui/icons/` (`icon.svg`, with `favicon-32.png` as fallback and `apple-touch-icon.png` for phones). In the page itself, use the name in type, not the icon.

**US-6.2 Agent log and call progress**
As a developer, I want to see what the agent is doing so that I can debug it.
- AC1: A progress line under the diary shows finished, current and upcoming steps for the current path.
- AC2: "Agent log" swaps the diary for a list: identity status, specialty, held time, then each tool call with result and real latency.
- AC3: Never shows the date of birth.

**US-6.3 (Optional) Local voice**
- AC1: Push-to-talk: record → faster-whisper → graph → Piper → playback.
- AC2: Log per-turn latency (STT, LLM, TTS) to show where time goes.

## 6. Non-functional rules

- Fake data only. Never add real names, real hospital content or real credentials. Patient turns are sent to a hosted model.
- Save model requests (the free tier has a daily limit): buttons, yes/no and dates are handled in code; the model is used only for free text. Unit tests use canned model replies and never call OpenRouter.
- Keep agent turns short: ≤ 2 sentences, ≤ 30 words, one question at a time.
- All tools typed (pydantic in/out). The LLM never calls HTTP directly, only tools.
- Every story ships with unit tests; `pytest` must pass before moving on.
- Small commits, one story per commit, message prefixed with the story id (e.g. `US-2.4: identity verification`).

## 7. Build order

1. US-0.1 → Epic 1 (mock Epic) with tests
2. US-6.1 (conversation and diary, with canned replies), so every later story can be tried in the browser
3. US-4.1 (emergency detection) and US-4.3 (redacted logs), then US-2.1 → US-2.6 with the new-appointment path (US-3.1)
4. US-3.2, US-3.3, US-3.4
5. US-6.2 (agent log and progress)
6. US-4.2 (tool reliability)
7. Epic 5 (evals) — then iterate on prompts until evals pass
8. US-6.3 (optional voice)

## 8. Kickoff prompt for Claude Code

> Read SPEC.md and design/chat-window.dc.html. The design file is a reference for look, copy and
> states; its conversation logic is a scripted demo, so don't copy that logic. We'll build Asha story by story, in the build order in section 7.
> Start with US-0.1: scaffold the project, create CLAUDE.md, pyproject.toml and .env.example.
> Before writing code for each story, show me a short plan. After each story, run the tests,
> show results, and wait for my go-ahead before the next story. Use fake data only.

## 9. Chat window design

The idea: a clinic front desk. You talk on one side, and the appointment diary fills in on the other.

| Item | Value |
|---|---|
| Font | Anek Latin (Google Fonts), falling back to Noto Sans, then sans-serif |
| Sizes | Asha's current line 38 px (28 px on phones); headings 34 px; body 17 px; nothing below 15 px |
| Conversation side, open times, current step | Marigold `#ffc21a` |
| Text, buttons, booked visit | Black `#161616` |
| Taken times | Grey `#e8e7e2` |
| Emergency | Red `#c4161c` with white text |
| Everything else | White, with thin `#c9c8c2` rules |
| Layout | Conversation 41% wide, diary the rest; stacked under 900 px |
| Icon | Black "A" on a marigold square, already supplied in `ui/icons/`. Do not redraw it. |
| Shape | Square corners. No bubbles, cards, shadows, gradients, icons or pills. |

`POST /chat` request: `{ "call_id": "abc", "text": "Tue 5 Jan, 10:00 AM", "slot_id": "s1" }` (`slot_id` is null unless a time was selected)

`POST /chat/reset` request: `{ "call_id": "abc" }`. It clears that call and returns the greeting in the same shape as
the `POST /chat` response. The page calls it on load and on "Start over".

`POST /chat` response:

```json
{
  "message": { "text": "Dr. Ortiz has three times open. Which suits you?", "note": null },
  "quick_replies": [
    { "label": "Tue 5 Jan, 10:00 AM", "slot_id": "s1" },
    { "label": "None of these", "slot_id": null }
  ],
  "diary": {
    "clinician": "Dr. Lena Ortiz", "specialty": "primary_care", "week_start": "2027-01-04",
    "blocks": [
      { "start": "2027-01-05T10:00", "minutes": 60, "status": "open", "slot_id": "s1" },
      { "start": "2027-01-05T11:00", "minutes": 60, "status": "taken", "slot_id": null }
    ]
  },
  "visit": null,
  "state": { "path": "new_appointment", "step": "choose_time", "identity": "verified",
             "emergency": false, "ended": false },
  "tool_calls": [{ "name": "search_slots", "result": "3 open times", "latency_ms": 208 }]
}
```

- `status` is one of `open`, `taken`, `held`, `mine`.
- Where the design demo and the stories differ, the stories win. For example, "None of these" follows US-3.1 AC5.
- `diary` is null until Asha knows the specialty.
- `visit` is the visit last booked or moved in this call (`start`, `minutes`, `clinician`, `specialty`), sent with
  "Anything else?" and the goodbye. The page shows it as a flat black block, like "Your visit" in the diary.
- If no model can read a typed message, the reply says so and offers the same buttons, plus "Talk to a person".
- On phones the progress line is at the top of the conversation. "Start over" asks first once a call is under way.
- `note` is an optional smaller second line, such as "You're booked. Anything else I can help with?"

## 10. Sample conversations

Use these for tone, and as the first four eval scenarios. All names are made up.

**Booking**
- Patient: I need to book a check-up
- Asha: What is your full name and date of birth?
- Patient: Maya Fernandes, 14 March 1988
- Asha: Is this for primary care or orthopedics?
- Patient: Primary care
- Asha: Dr. Ortiz has three times open. Which suits you?
- Patient: Tue 10:00
- Asha: Tue 5 Jan at 10:00 AM. Shall I book it?
- Patient: Yes
- Asha: See you Tue 5 Jan at 10:00 AM. *(note: You're booked. Anything else I can help with?)*
- Patient: No, that's all
- Asha: Thanks for calling. Take care.

**Cancelling** (starts after identity is verified)
- Asha: You have Mon 4 Jan at 3:00 PM. Move it or cancel it?
- Patient: Cancel it
- Asha: Cancel Mon 4 Jan at 3:00 PM?
- Patient: Yes
- Asha: Your visit is cancelled. *(note: Anything else I can help with?)*

**Failed verification**
- Asha: What is your full name and date of birth?
- Patient: Maya
- Asha: I need both your full name and date of birth, please.
- Patient: I don't remember
- Asha: Connecting you to the front desk. *(note: I couldn't confirm who you are, so a person will help.)*

**Emergency** (can happen at any step)
- Patient: Actually, I have chest pain
- Asha: Call your local emergency number now. *(note: This may be an emergency. I have stopped the booking and sent this to staff.)*
