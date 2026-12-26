# Asha: full app spec (version 2)

Asha is a practice clinic app. Patients book visits by talking to an automated assistant. Staff see who needs a person, what was booked, and how well Asha is doing.

Version 1 (the single-page conversation with the diary) is already built from `SPEC.md`. This spec turns it into a full app. **Extend the existing code. Do not start again.**

**Fake data only.** Never use real patients, real clinics, or anything copied from an employer's system.

## 1. What to read first

| File | What it is for |
|---|---|
| `design/screens/*.png` | How every screen should look, on desktop and phone. Match these. |
| `design/*.dc.html` | The design source: exact copy, spacing, colours and states. They do not open in a browser. Read them as reference. Their logic is a scripted demo, so do not copy it. |
| `ui/tokens.css` | Colours, type, focus ring and buttons. Use these variables everywhere. |
| `ui/logo/`, `ui/icons/` | The finished logo and icons. Do not redraw them. These replace the version 1 icons. |
| `SPEC.md` | Version 1. Its rules on safety, tools, retries, logging and evals still apply. Where the two disagree, this file wins. |

## 2. Screens

| Screen | URL | Design file | Phase |
|---|---|---|---|
| Home | `/` | `Home` | A |
| Talk to Asha | `/talk` | `Talk` | A |
| My visits | `/visits` | `Visits` | A |
| Staff sign in | `/staff/sign-in` | `SignIn` | A |
| Front desk | `/staff` | `Desk` | A |
| Diary | `/staff/diary` | `Diary` | A |
| Calls | `/staff/calls` | `Calls` | B |
| Answers | `/staff/answers` | `Answers` | B |
| Tests | `/staff/tests` | `Tests` | B |

Keep the version 1 approach: plain HTML, CSS and JavaScript served by FastAPI, with no build step. Share one header, one staff menu and one stylesheet across pages. If the existing code uses something else, keep what is there and say so.

## 3. Design rules

- Marigold marks the next thing to do and open times. Each screen has one main action.
- Red is only for urgent or failed. Green is only for done. Never rely on colour alone: always add words.
- Text is at least 16 px; body is 18 px. Buttons and fields are at least 44 px high.
- Write like the design: short, plain sentences, sentence case, no jargon.
- Every page works at 390 px wide with no sideways scrolling of the page itself. Wide tables and the diary scroll inside their own box.
- Everything works by keyboard, with the focus ring from `tokens.css`. New messages from Asha are announced to screen readers.
- Browser tab icon: `ui/icons/icon.svg`, with `favicon-32.png` as fallback and `apple-touch-icon.png` for phones.

## 4. Data

Add these to the existing SQLite database. Keep the existing patient, slot and appointment tables.

| Table | Fields |
|---|---|
| `calls` | id, patient_id (nullable), started_at, ended_at, path, outcome (`booked`, `moved`, `cancelled`, `answered`, `handed_off`, `emergency`, `abandoned`), current_step, rating (`good`, `bad`, null) |
| `call_turns` | id, call_id, speaker (`patient`, `asha`), text, think_ms, tool_ms, created_at |
| `handoffs` | id, call_id, reason (`emergency`, `other_specialty`, `not_verified`, `asked_for_person`, `unclear`, `system_down`), summary, wanted, status (`waiting`, `taken`, `sorted`), taken_by, created_at, taken_at |
| `answers` | id, question, answer, updated_at |
| `unanswered` | id, question, times_asked, last_asked_at |
| `reminders` | patient_id, day_before, two_hours_before, email_details |
| `staff` | id, name, email, password_hash, role |
| `test_runs` | id, started_at, finished_at, passed, total |
| `test_results` | id, run_id, scenario, passed, expected, actual |

- Add `booked_by` (`asha`, `staff`) and `call_id` (nullable) to appointments.
- Names, dates of birth and phone numbers are masked in log files. Staff screens may show them after sign in.
- In `call_turns`, replace the turn where a patient gives their identity with "Name and date of birth given".

## 5. API

| Method and path | Purpose |
|---|---|
| `POST /api/talk` | One turn. Body: `call_id` (null to start), `text` or `choice`. |
| `POST /api/talk/back` | Return to the previous step. |
| `GET /api/visits` | The verified patient's next and earlier visits. |
| `POST /api/visits/{id}/cancel`, `POST /api/visits/{id}/restore` | Cancel, and undo. Restore fails with 409 if someone has taken the time. |
| `PUT /api/reminders` | Save the three reminder choices. |
| `POST /api/staff/sign-in`, `POST /api/staff/sign-out` | Staff session. |
| `GET /api/staff/handoffs`, `POST /api/staff/handoffs/{id}/take`, `POST .../{id}/release` | Front desk list, take, undo. |
| `GET /api/staff/live` | Calls in progress with their current step. |
| `GET /api/staff/diary?date=` | All doctors for one day. |
| `GET /api/staff/calls`, `GET /api/staff/calls/{id}`, `PUT .../{id}/rating` | Call list, one call, rating. |
| `GET /api/staff/answers`, `PUT /api/staff/answers` | Known and missing answers, save. |
| `POST /api/staff/tests/run`, `GET /api/staff/tests` | Run the evals, read results. |

`POST /api/talk` returns:

```json
{
  "call_id": "c_123",
  "step": "time",
  "step_number": 3,
  "line": "Which time suits you?",
  "help": "Dr. Lena Ortiz has these times open. Each visit is one hour.",
  "choices": [],
  "days": [
    { "label": "Tuesday 5 January", "slots": [{ "id": "s1", "label": "10:00 AM" }] }
  ],
  "has_later": true,
  "visit": { "who": "Maya Fernandes", "clinic": "Primary care", "doctor": "Dr. Lena Ortiz", "when": null },
  "can_go_back": true,
  "ended": false
}
```

`step` is one of `need`, `id`, `clinic`, `time`, `confirm`, `done`, `manage`, `cancel`, `gone`, `ask`, `answer`, `staff`, `sos`. `step_number` is 1 to 4 for `id`, `clinic`, `time` and `confirm`, otherwise null.

All `/api/staff/*` paths except sign in return 401 without a staff session.

## 6. Phase A stories

**A-1 Shared shell**
As a user, I want every page to look and behave like one app.
- AC1: `tokens.css`, the logo, the patient header and the staff menu are shared by every page.
- AC2: The staff menu marks the current page and has Sign out.
- AC3: Unknown URLs show a plain page with a link home.

**A-2 Home**
As a patient, I want to start quickly.
- AC1: Matches the design, including hours, phone number and the emergency line.
- AC2: "Book a visit", "Change or cancel a visit", "Ask a question" and "Talk to a person" each open `/talk` already on that step.

**A-3 Booking in four steps**
As a patient, I want short, clear steps so that I always know where I am.
- AC1: The steps are who, clinic, time, check and book, shown as "Step 3 of 4: pick a time" with a bar.
- AC2: Name and date of birth are two labelled fields. An unusable entry shows a plain message; a second failure hands off to staff.
- AC3: Only open times are shown, grouped by day. "See later times" shows the following days. Never show taken times to patients.
- AC4: Nothing is booked until the patient says yes on the last step.
- AC5: Back returns to the previous step without losing earlier answers.
- AC6: Typing in their own words works on every step that has the message box, and buttons and typing reach the same result.
- AC7: If the chosen time was just taken, say so and show the times again.

**A-4 Your visit so far**
As a patient, I want to check what Asha has understood.
- AC1: The panel shows who, clinic, doctor, and day and time. Empty ones say "Not chosen yet".
- AC2: Change goes straight to that step. Changing the clinic clears the chosen time.
- AC3: "What we've said" opens the conversation so far.

**A-5 Help at any time**
- AC1: "Talk to a person" is always visible and hands off from any step.
- AC2: "Larger text" makes the page 20% larger and is remembered in that browser.
- AC3: The emergency check from version 1 runs on every typed message before the model. It stops the booking, shows the red message, creates an `emergency` handoff, and offers "This isn't an emergency, go back".

**A-6 Change or cancel**
- AC1: Asha finds the next visit and offers move, cancel or keep.
- AC2: Moving frees the old time and takes the new one in a single transaction.
- AC3: Cancelling asks for a yes first.

**A-7 My visits**
- AC1: A patient who has not been verified in this browser session is asked for name and date of birth first.
- AC2: Shows the next visit, what to bring, reminders and earlier visits. With no next visit, it offers to book one.
- AC3: Cancel asks to confirm, then offers Undo.
- AC4: Reminder choices are saved. **Do not send any texts or emails.**

**A-8 Demo staff sign in**
- AC1: The seed creates one demo staff account. Its password comes from `.env`, and `.env.example` shows a placeholder.
- AC2: Passwords are hashed. The session is an HttpOnly, SameSite=Lax cookie that ends after 8 hours.
- AC3: A wrong email or password shows the same message for both. After 5 failures, wait 1 minute.
- AC4: Show and Hide work on the password field.
- AC5: The README says this is demo security, not enough for a real clinic.

**A-9 Front desk**
As front desk staff, I want to see who needs me first.
- AC1: Emergencies come first, in red, then the longest wait.
- AC2: Choosing a person shows the summary, what Asha knows and the last things said.
- AC3: Taking someone marks them as yours and lowers the count. Undo puts them back.
- AC4: If a colleague has already taken them, say who.
- AC5: Live calls show the current step. The page refreshes every 5 seconds without moving the selection or focus.

**A-10 Diary**
- AC1: Shows four doctors for one day, with day buttons for the week.
- AC2: Filters: everything, open times, booked by Asha, booked by staff, each with its count. The others fade; they do not disappear.
- AC3: Choosing a visit shows who booked it. "Review the call" appears for visits booked by Asha. Until Phase B, leave that button out.

## 7. Phase B stories

**B-1 Calls**
- AC1: Lists today's calls with result and length, and a filter for calls sent to staff.
- AC2: One call shows each turn, with a bar for thinking time and time waiting for the clinic system, using real timings.
- AC3: "No, add it to the tests" saves the rating and drafts a scenario in `evals/drafts/`. It is not run until someone reviews it.

**B-2 Answers**
- AC1: Questions Asha could not answer are grouped, with how often each was asked in the last 7 days.
- AC2: Saving an answer (30 words at most) updates the knowledge search straight away.
- AC3: Known answers can be edited.

**B-3 Tests**
- AC1: Shows the latest result, and each scenario's last 8 runs. Passes and failures differ by symbol as well as colour.
- AC2: The newest failure shows what the caller said, what Asha should have done and what Asha did.
- AC3: "Run them again" runs the evals in the background with progress. Only one run at a time.
- AC4: Tests use a separate test database.

**B-4 Two requests in one sentence**
- AC1: "Book me a check-up, and where do I park?" books the visit, then answers the parking question.

## 8. Tests

- Each story has tests. Run the full suite, including the version 1 evals, before calling it done.
- Browser tests (Playwright) cover: book, move, cancel and undo, failed identity, asking for a person, emergency, staff taking and releasing a handoff, and staff pages refusing visitors who are not signed in.
- Take screenshots at 1360 px and 390 px wide and compare them with `design/screens/`.

## 9. Order

1. Look at the existing code, and list what can be reused and what must change.
2. A-1, A-2
3. A-3, A-4, A-5, A-6
4. A-7
5. A-8, A-9, A-10
6. Phase B, in order

Commit after each story.

## 10. Kickoff prompt

Paste this into Claude Code from the project folder:

> Read SPEC-V2.md, then look at the pictures in design/screens and the tokens in ui/tokens.css.
> Version 1 of this app is already in this folder. Do not start again and do not delete working code.
> First, look through the existing code and tell me what you will reuse, what has to change, and
> anything in the spec that conflicts with it. Do not write code yet.
> After I approve, build one story at a time in the order in section 9. For each one, show me a
> short plan, build it, run the tests, compare your screenshots with design/screens, and wait for
> my go-ahead before the next story. Use fake data only.

## 11. Agreed changes

Where this section and the rest of the spec disagree, this section wins.

- **Emergencies:** "This isn't an emergency, go back" lets the patient carry on. The front desk still gets the alert.
- **Orthopedics:** step 2 also asks where the problem is. It catches emergencies, and gives visits a reason to show.
- **Handoff reasons:** as well as those in section 4, `medical_question`, `no_suitable_time` and `no_answer`.
- **Two doctors per clinic:** offer one doctor's times at a time, as drawn.
- **Data:** Asha's own tables (calls, handoffs, answers, reminders, staff, tests) go in a separate database file.
  Patients, slots and appointments stay in mock Epic, which Asha only reaches through its API.
- **Conversations** are saved there for staff, with identity answers replaced. Log files still never hold what was typed.
- **Tests page:** "Run them again" uses the prepared AI replies. Using the real model is a separate choice.
- **B-4** already works in version 1. Keep it working.
- **Playwright** needs a large browser download, so ask before adding it.
- **Two doctors, in order:** the first doctor's times come first, week by week, then "See another doctor's times".
  A patient moving a visit starts with the doctor they already have.
- **`/api/talk`** also takes `turn`, so an answer sent twice counts once, and also returns `turn`, `done`, `error` and
  `can_type`. Each choice is `{id, label, hint}`. The two identity boxes are sent as one `text`.
- **Back** isn't offered once a visit is booked, moved or cancelled, or the call has ended. It never gives more tries at
  an identity check.
- **Version 1's `/chat`** and its page are gone. `/api/talk` replaces them.
- **Your visit so far (A-4):** `/api/talk` returns `visit` (`who`, `clinic`, `doctor`, `when`, `can_change`) and `said`,
  the conversation. Change sends the choice `change-who`, `change-clinic` or `change-when`.
- **Changing who** checks the new person's identity again. Failed tries still count, and nobody can go back into someone
  else's visit once they are verified. The clinic can't change while moving a visit.
- **"What we've said"** shows "Name and date of birth given" instead of the answer to the identity question.
- **The patient's name** comes from the record for the panel. It is never logged or added to what the model is sent.
- **Help at any time (A-5):** each emergency is added to the call's `alerts` when it happens. Going back, or asking for a
  person from the red screen, never removes it, and a later handoff summary mentions it. A-9 shows alerts to staff.
- **"Larger text"** is on the Talk page only, as drawn. It enlarges everything below the header.
- **Change or cancel (A-6):** with more than one upcoming visit, Asha asks which one instead of assuming the next. If a
  visit was cancelled meanwhile, such as in another tab, Asha says so and offers the visits that are left.
- **My visits (A-7):** the page signs in with `POST /api/visits/sign-in` and out with `POST /api/visits/sign-out`. The
  session is a random cookie, kept in memory, and ends after 30 unused minutes. Two failed tries lock that session.
- **Talk and My visits** share it: being verified in Talk opens My visits. The other way round, only the links on My
  visits (move, book) carry the patient into Talk. Any other way in still asks who the visit is for.
- **Undo** works only for visits cancelled on My visits in the same session, while the time is free and still ahead.
- **Visits have a reason** in mock Epic, from the orthopedics question. Without one, the page says "Visit".
- **"After that"** lists visits booked after the next one, which the design doesn't show.
- **Asha's own database** is `asha.sqlite` (`ASHA_DB_PATH`). It starts with `reminders`. The page says nothing is sent.
- **Staff sign in (A-8):** the demo account is Nadia Rahman, `nadia@clinic.example`. Its password always follows
  `STAFF_PASSWORD` in `.env`. Until that is set, or while it is still the placeholder, nobody can sign in.
- **Every `/staff` page** needs the session too, not only the API. Visitors go to sign in, then on to the page they
  wanted. Sessions are kept in memory, so a restart signs staff out.
- **The 1-minute wait** counts wrong tries by everyone together, so changing the email or browser gives no more tries.
- **Front desk (A-9):** `handoffs` holds everything the page shows, including the last four things said, so it works
  without the `calls` tables, which come with B-1. It also has `team`, `name`, `phone`, `identity` and `done`.
- **One line per person:** if someone needs help twice in a call, their line is updated, and an emergency stays red. They
  get a new line only if someone had already taken the first, or if the call is now about another patient.
- **Order:** emergencies, then everyone else, longest wait first in each group. The design's example shows shorter waits
  first. People I took in the last 8 hours stay at the end of the list, so Undo keeps working.
- **Callers Asha couldn't confirm** show the name they gave, marked "Failed twice" or "Not confirmed". Their date of birth
  is never kept, and there is no phone number to call.
- **The button** says "Take this one" instead of "Take the call": this demo has no phone line to answer.
- **Live calls** are those with a message in the last 5 minutes.
- **The patient's phone number** now comes with the record lookup and is kept with the call, so staff can call back even
  when the clinic system is down. It is never logged, sent to the model or said by Asha.
- **Diary (A-10):** names come from a new mock Epic route, `GET /Diary?date=`, used only by staff pages. The older routes
  still never say who has a time. Visits have `booked_by`, and `call_id` for "Review the call" in B-1.
- **Taken times have patients:** the seed adds the 17 people from the Diary design and gives them the taken times from
  today on, booked by staff. Only visits Asha really booked say so. Moving a visit doesn't change who booked it.
- **Blocked:** taken times longer than two hours have no patient, like the design's "Surgery block". Open times that have
  passed say "Not booked". Neither is counted.
- **Other weeks:** two small buttons beside the days, which the design doesn't show, go to the week before or after.
- **Calls (B-1):** a call is saved from the patient's first answer, after every turn, so opening the Talk page isn't a
  call. Calls from before B-1 weren't kept. Two people using one call are never mixed up: it shows the last one, and what
  the patient said is labelled "Caller".
- **Timings** are measured, not sample figures. Yellow is time in mock Epic, retries included. Dark is everything else,
  such as the AI. When a reply takes over two seconds, all the bars in that call shrink to fit.
- **Results** come from what happened, not from the AI, so titles are plain ("Maya booked a visit"). A call that stops
  for 5 minutes says "Left before finishing". A call can be rated once it has finished or stopped.
- **Draft tests** go to `evals/drafts/`, which isn't committed because it can hold what a patient typed. The sample
  patient replaces the real name and date of birth. "expect" says what happened, for the reviewer to correct. Rating a
  call twice never overwrites a draft.
- **"Review the call"** is now in the Diary for visits Asha booked, if the call was saved.
- **Answers (B-2):** what staff write is saved in Asha's database, over the answers in `faq/`, which stay as they are.
  Practice conversations only use `faq/`, so editing an answer can't make them fail.
- **Unanswered questions:** `unanswered` has a row for each time a question was asked, not a total, so that the last 7 days
  can be counted. Dates and phone numbers in them are masked. A question leaves the list once Asha can answer it.
- **A closer match** (0.65, not 0.6) is needed for questions staff answer, and for grouping. They have one wording, and
  "Do you give travel vaccines?" and "Do you do flu jabs?" score 0.6.
- **Length:** an answer can have 30 words and two sentences. "Anything else I can help with?" follows it, so a reply with a
  long answer can come to 36 words.
- **Tests page (B-3):** the practice conversations run in a program of their own, each with a fresh clinic in memory. That is
  the separate test database: no file is used, and patients using Asha meanwhile notice nothing. They use the answers in
  `faq/`, not what staff wrote.
- **Runs** are saved once they finish, so a run that stops halfway isn't counted. Runs from the terminal aren't shown.
  `test_runs` also has `real_ai`, and `test_results` has `should` and `said`. A result can also be "the AI didn't answer".
- **The panel** shows the newest failure in the last 8 runs, or nothing if there was none. "Where to look" gives a command
  that saves the whole conversation, because code can't tell which step is at fault.
