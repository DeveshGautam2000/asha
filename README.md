# Asha

[![Tests](https://github.com/DeveshGautam2000/asha/actions/workflows/tests.yml/badge.svg)](https://github.com/DeveshGautam2000/asha/actions/workflows/tests.yml)

An AI clinic scheduling assistant. Patients book, move and cancel visits in their own words, and staff see who needs a
person. It runs against a simulated patient record system called mock Epic. Every patient, doctor and visit is made up,
and nothing connects to the real Epic.

![Asha offering open times, with the visit so far beside them](docs/images/booking.png)

| Front desk: emergencies first, then the longest wait | Diary: who booked each visit |
|---|---|
| ![The front desk page, with a possible emergency at the top](docs/images/front-desk.png) | ![The diary page, with four doctors for one day](docs/images/diary.png) |

## What it does

- **Patients** check who they are, then book, move or cancel a visit, or ask a clinic question. They can use buttons or
  type, and can ask for a person at any time.
- **Staff** sign in to see who is waiting and why, the diary, and each call with its real timings.
  They can also answer questions Asha couldn't.
- **Emergencies** stop the booking, tell the patient to call for help, and go to the top of the front desk list.

The staff page for running the tests is still being built.

## How it works

```mermaid
flowchart LR
    P[Patient and staff pages] --> API[Agent API<br>FastAPI]
    API --> E{Emergency<br>patterns}
    E -->|possible emergency| D[Front desk]
    E -->|otherwise| G[Conversation<br>LangGraph]
    G -->|free text only| M[AI model<br>OpenRouter]
    G -->|clinic questions| F[Answer search<br>ChromaDB]
    G -->|typed tools| R[Mock Epic<br>FastAPI, SQLite]
    G -->|needs a person| D
```

| Folder | What is in it |
|---|---|
| `agent/` | The conversation, its tools, the emergency check and the logs |
| `api/` | The API and pages for patients and staff |
| `mock_epic/` | The simulated patient record system |
| `ui/` | Plain HTML, CSS and JavaScript, with no build step |
| `faq/` | The clinic's answers |
| `evals/` | Whole practice conversations |

## Design decisions

- **The model only reads free text.** Code handles buttons, yes or no, dates and every booking. This is faster and easier
  to test, and the model can't book anything by itself.
- **Emergencies are checked by fixed patterns first,** before the model sees the message. The model is a second check.
  False alarms are accepted, because a miss is far worse.
- **Clinic answers are read out as written.** The search finds the closest one, and the model never rewords it. If nothing
  is close enough, the patient goes to staff.
- **Retries can't book twice.** Each booking carries a key, so repeating a request after a lost reply is safe. If the
  record system stays down, Asha hands off to staff.
- **Backup models** are tried in turn when the main one fails, within a time limit.
- **Logs never hold what the patient typed.** Names, dates of birth and phone numbers are masked as a second guard.

## Testing

- **Over 1,000 automated tests.** None of them calls the AI model.
- **22 practice conversations,** which check Asha's path, the handoff and every change to the diary. They cover bookings,
  emergencies, failed identity checks and outages.
- **GitHub runs both** on every push to `main` and every pull request.

All 22 conversations also passed with a real model (`nvidia/nemotron-3.5-super-vl:free`) in one run on 26 December 2026,
before the current pages were built. Those results can vary between runs.

```
uv run pytest
uv run python evals/run_evals.py --offline   # prepared AI replies, no API key needed
uv run python evals/run_evals.py             # the real model
```

## Start it

1. Install [uv](https://docs.astral.sh/uv/), then run `uv sync`.
2. Copy `.env.example` to `.env` and fill it in. The file explains each setting. Asha needs an OpenRouter key and model to
   understand free text. The buttons work without them.
3. Run `uv run asha-dev` and open http://localhost:8000.

To try a booking, use the made-up patient Maya Fernandes, born 14 March 1988.

### Staff pages

Set `STAFF_PASSWORD` in `.env`, restart, then sign in at http://localhost:8000/staff/sign-in as `nadia@clinic.example`.
To change the password, change it in `.env` and restart.

## Known limits

**This is demo security, not enough for a real clinic.** Passwords are hashed, sessions end after 8 hours, and five
wrong tries mean a one-minute wait. But there is one shared account whose password sits in a plain file, with no second
step such as a code, no password reset, no different access for different roles, and no record of who looked at what.
Patients are only asked for a name and date of birth, which other people may know. Never put real patient data in it.

- The emergency patterns catch common wordings, not every one. They have not been reviewed by a clinician.
- What patients type goes to a hosted AI model, and conversations are saved unencrypted for the staff pages.
- It runs on one computer. Sessions and calls in progress are kept in memory, so a restart ends them.

## How it was built

Built with AI-assisted development in Claude Code, one story at a time, from the written specs in [SPEC.md](SPEC.md) and
[SPEC-V2.md](SPEC-V2.md).
