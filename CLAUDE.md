# Asha

Learning replica of a clinic scheduling assistant. `SPEC-V2.md` is the source of truth for the full app, starting
with its section 11 (agreed changes). `SPEC.md` (version 1, already built) still applies where they don't disagree.
`design/screens/` shows how each page should look; `design/*.dc.html` has the exact copy and styles (not the logic).

## Commands
- `uv sync`: install everything
- `uv run asha-dev`: start mock Epic (8001) and the agent API with the app's pages (http://localhost:8000)
- `uv run pytest`: run the tests
- `uv run python evals/run_evals.py --offline`: check whole conversations; without `--offline` it uses the real model

## Rules
- Fake data only. No real names, hospital content or credentials. Patient turns go to a hosted model.
- The only model provider is OpenRouter. No local model.
- Never log what the patient typed. Log through `agent/logs.py`, which masks names, dates of birth and phone numbers.
- Never read out, log or commit the API key. It lives in `.env`, which is gitignored.
- Don't change the tech stack in SPEC.md section 2 without asking.
- Use code for buttons, yes/no and dates. Use the model only for free text: the free tier has a daily limit.
- Tests never call OpenRouter; use canned replies.
- The model never calls HTTP itself, only typed tools.
- Asha's turns: at most 2 sentences and 30 words, one question at a time.
- UI is plain HTML, CSS and JavaScript. No Node, no build step.
- Pages share one header, staff menu and stylesheet: `api/pages.py`, `ui/pages/` and `ui/app.css`. Use the colours in `ui/tokens.css`.

## Working story by story
Follow the build order in SPEC-V2.md section 9. Show a short plan before each story. Afterwards run the tests,
show the results and wait for the go-ahead. One commit per story, prefixed with its id (`US-1.1: patient lookup`).
