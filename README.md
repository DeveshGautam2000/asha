# Asha

A practice clinic app. Patients book, move and cancel visits by talking to an automated assistant, and staff see who
needs a person. Every patient, doctor and visit is made up.

## Start it

1. Install [uv](https://docs.astral.sh/uv/), then run `uv sync`.
2. Copy `.env.example` to `.env` and fill it in. The file explains each setting.
3. Run `uv run asha-dev` and open http://localhost:8000.

Run the tests with `uv run pytest`.

## Staff pages

Set `STAFF_PASSWORD` in `.env`, restart, then sign in at http://localhost:8000/staff/sign-in as `nadia@clinic.example`.
To change the password, change it in `.env` and restart.

**This is demo security, not enough for a real clinic.** Passwords are hashed, sessions end after 8 hours, and five
wrong tries mean a one-minute wait. But there is one shared account whose password sits in a plain file, with no second
step such as a code, no password reset, no different access for different roles, and no record of who looked at what.
Patients are only asked for a name and date of birth, which other people may know. Never put real patient data in it.
