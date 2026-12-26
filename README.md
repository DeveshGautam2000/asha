<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
  <img src="docs/images/banner-light.svg" alt="Asha, an AI assistant for clinic visits" width="100%">
</picture></p>

[![Tests](https://github.com/DeveshGautam2000/asha/actions/workflows/tests.yml/badge.svg)](https://github.com/DeveshGautam2000/asha/actions/workflows/tests.yml)

Asha is an AI-powered application that handles clinic calls from start to finish. Patients book, move or cancel visits and
ask questions in their own words. When something needs a person, Asha hands over to staff with a summary.

It runs against a simulated patient record system called mock Epic. **Every patient, doctor and visit is made up,** and
nothing connects to the real Epic.

**[See it](#see-it)** · **[Where the AI is used](#where-the-ai-is-used)** · **[How it works](#how-it-works)** · **[Run it](#run-it)** · **[Testing](#testing)** · **[Known limits](#known-limits)**

![Asha offering open times, with the visit so far beside them](docs/images/booking.png)

## See it

### For patients

| Start | Pick a time | Possible emergency |
|:---:|:---:|:---:|
| <img src="docs/images/phone-home.png" alt="The home page on a phone" width="240"> | <img src="docs/images/phone-time.png" alt="Choosing a time on a phone" width="240"> | <img src="docs/images/phone-emergency.png" alt="A red message saying to call the local emergency number now" width="240"> |

Patients can type or use buttons, go back, and ask for a person at any time. One sentence can hold two requests, such as
"I need to cancel my visit, and where can I park?"

### For staff

**Front desk:** who needs a person and why, with possible emergencies first.

![The front desk page, with a possible emergency at the top](docs/images/front-desk.png)

| Diary: who booked each visit | Calls: every turn, with real timings |
|---|---|
| ![The diary page, with four doctors for one day](docs/images/diary.png) | ![The calls page, showing one conversation and how long each reply took](docs/images/calls.png) |
| **Answers: teach Asha what it didn't know** | **Tests: run the practice calls again** |
| ![The answers page, with unanswered questions and an answer box](docs/images/answers.png) | ![The tests page, with the last 8 runs of each practice call](docs/images/tests.png) |

## Where the AI is used

| Job | How |
|---|---|
| Understanding free text | A hosted language model returns structured data that is checked before use |
| Running the conversation | A LangGraph agent decides the next step and calls typed tools |
| Finding clinic answers | Search by meaning, with embeddings that run on your own computer |
| Spotting emergencies | Fixed word patterns first, then the model as a second check |

**Where it isn't:** ordinary code handles buttons, dates, yes or no, and every booking. The model never makes a booking
itself, and clinic answers are read out exactly as staff wrote them.

## How it works

```mermaid
flowchart LR
    P[Patient and<br>staff pages] --> API[Agent API<br>FastAPI]
    API --> E{Emergency<br>patterns}
    E -->|possible emergency| D[Front desk]
    E -->|otherwise| G[Conversation<br>LangGraph]
    G -->|free text only| M[Language model<br>OpenRouter]
    G -->|clinic questions| F[Answer search<br>ChromaDB]
    G -->|typed tools| R[Mock Epic<br>FastAPI, SQLite]
    G -->|needs a person| D
```

**Built with** Python 3.12, FastAPI, LangGraph, ChromaDB, SQLModel and SQLite, and any OpenRouter model that supports
structured outputs. The pages are plain HTML, CSS and JavaScript, with no build step.

<details>
<summary><b>What is in each folder</b></summary>

| Folder | What is in it |
|---|---|
| `agent/` | The conversation, its tools, the emergency check and the logs |
| `api/` | The API and pages for patients and staff |
| `mock_epic/` | The simulated patient record system |
| `ui/` | Plain HTML, CSS and JavaScript |
| `faq/` | The clinic's answers |
| `evals/` | Whole practice conversations |
| `tests/` | The automated tests |

</details>

### Design decisions

- **Emergencies come before everything.** The patterns run before the model sees a message. False alarms are accepted,
  because a miss is far worse.
- **Asha doesn't guess.** If no clinic answer is close enough, the patient goes to staff, and the question appears on the
  Answers page.
- **Retries can't book twice.** Each booking carries a key, so repeating a request after a lost reply is safe. If the
  record system stays down, Asha hands over to staff.
- **Backup models** are tried in turn when the main one fails, within a time limit.
- **Logs never hold what the patient typed.** Names, dates of birth and phone numbers are masked as a second guard.

## Run it

You need [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/DeveshGautam2000/asha.git
cd asha
uv sync
uv run asha-dev
```

Open http://localhost:8000 and book a visit as the made-up patient **Maya Fernandes, born 14 March 1988**. The buttons
work without any setup. The first start also downloads the search model for clinic questions, which is about 80 MB.

**To type in your own words,** copy `.env.example` to `.env` and add an [OpenRouter](https://openrouter.ai/) key and model.
Free models work. The file explains each setting.

**To see the staff pages,** set `STAFF_PASSWORD` in `.env`, restart, then sign in at http://localhost:8000/staff/sign-in as
`nadia@clinic.example`.

## Testing

- **Over 1,000 automated tests.** None of them calls the language model.
- **22 practice conversations** check Asha's path, the handover and every change to the diary. They cover bookings,
  emergencies, failed identity checks and outages.
- **GitHub runs both** on every push to `main` and every pull request.

```
uv run pytest
uv run python evals/run_evals.py --offline   # prepared AI replies, no key needed
uv run python evals/run_evals.py             # the real model
```

All 22 conversations also passed with a real model (`nvidia/nemotron-3.5-super-vl:free`) in one run on 26 December 2026,
before the current pages were built. Results with a real model can vary between runs.

## Known limits

**This is demo security, not enough for a real clinic.** Never put real patient data in it.

- **Security is basic.** Passwords are hashed, sessions end after 8 hours, and five wrong tries mean a one-minute wait. But
  there is one shared staff account whose password sits in a plain file, with no second step such as a code, no different
  access for different roles, and no record of who looked at what.
- **Patients only give a name and date of birth,** which other people may know.
- **The emergency patterns catch common wordings, not every one.** A clinician hasn't reviewed them.
- **What patients type goes to a hosted model,** and conversations are saved unencrypted for the staff pages.
- **It runs on one computer.** A restart ends sign-ins and calls in progress.

## How it was built

I built Asha with AI-assisted development in Claude Code, one story at a time, from the written specs in
[SPEC.md](SPEC.md) and [SPEC-V2.md](SPEC-V2.md).
