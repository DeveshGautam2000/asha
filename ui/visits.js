// The My visits page. The server checks who the patient is, and that each visit is theirs.

const $ = (id) => document.getElementById(id);
const who = $("who"), error = $("error"), buttons = $("buttons");
const boxes = [...document.querySelectorAll(".reminders input")];
const FAILED = "Sorry, something went wrong. Please try again, or call 555-0142.";

let mine = null; // the last reply
let busy = false;

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(className, text, onClick) {
  const element = make("button", `btn ${className}`, text);
  element.type = "button";
  element.addEventListener("click", onClick);
  return element;
}

function link(className, text, href) {
  const element = make("a", `btn ${className}`, text);
  element.href = href;
  return element;
}

function show(element, text) {
  element.textContent = text ?? "";
  element.hidden = !text;
}

function showError(text) {
  show(error, text);
  // Mark only the box the message is about.
  $("name").setAttribute("aria-invalid", /\bname\b/.test(text ?? ""));
  $("birthdate").setAttribute("aria-invalid", /date of birth/.test(text ?? ""));
}

// Returns { ok, status, data, message }. It never throws.
async function call(method, path, body) {
  try {
    const response = await fetch(`/api/${path}`, {
      method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body),
      signal: AbortSignal.timeout(60000),
    });
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    return { ok: response.ok, status: response.status, data, message: typeof data?.detail === "string" ? data.detail : FAILED };
  } catch {
    return { ok: false, status: 0, data: null, message: FAILED };
  }
}

// One thing at a time, so pressing twice can't do it twice.
async function once(action) {
  if (busy) return;
  busy = true;
  $("top").setAttribute("aria-busy", true);
  await action();
  busy = false;
  $("top").setAttribute("aria-busy", false);
}

function drawTop(title, when, about, ...items) {
  $("title").textContent = title;
  show($("when"), when);
  show($("about"), about);
  showError(null);
  buttons.replaceChildren(...items);
  who.hidden = true;
}

// Move keyboard and screen reader users to what changed.
function focusTop() {
  $("top").focus({ preventScroll: true });
  scrollTo({ top: 0 });
}

// ---------- Who it is ----------

function askWho(message) {
  mine = null;
  drawTop("My visits", "First, who are you?", "We ask so that nobody else can see or change your visits.");
  who.hidden = false;
  $("more").hidden = $("sign-out").hidden = true;
  who.querySelector("button").before(error);
  showError(message);
}

who.addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("name").value.trim(), birthdate = $("birthdate").value.trim();
  if (!name || !birthdate) {
    // An empty box is a slip, so it doesn't use up a try.
    showError(name ? "Please enter your date of birth, for example 14 March 1988." : "Please enter your first and last name.");
    $(name ? "birthdate" : "name").focus();
    return;
  }
  once(async () => {
    showError(null);
    const reply = await call("POST", "visits/sign-in", { name, birthdate });
    if (!reply.ok) return showError(reply.message);
    who.reset();
    await load();
    focusTop();
  });
});

$("sign-out").addEventListener("click", () => once(async () => {
  const reply = await call("POST", "visits/sign-out");
  if (reply.ok) location.replace("/");
  else showError(FAILED);
}));

// ---------- Visits ----------

async function load() {
  const reply = await call("GET", "visits");
  if (reply.status === 401) return askWho();
  buttons.before(error);
  if (!reply.ok) {
    drawTop("My visits", "I can't show your visits", null, button("btn-primary", "Try again", () => once(load)));
    $("more").hidden = true;
    return showError(reply.message);
  }
  mine = reply.data;
  $("sign-out").hidden = $("more").hidden = false;
  drawNext();
  drawMore();
}

function drawNext() {
  const visit = mine.next;
  $("before").hidden = !visit;
  if (!visit) {
    return drawTop(`Hello, ${mine.first_name}`, "You have no upcoming visits", "Would you like to book one?",
      link("btn-primary", "Book a visit", "/talk?need=book&from=visits"));
  }
  drawTop(`${mine.first_name}, your next visit is`, visit.when, visit.about,
    link("btn-primary", "Move this visit", `/talk?need=change&from=visits&visit=${visit.id}`),
    button("btn-secondary", "Cancel this visit", askToCancel));
}

function askToCancel() {
  const keep = button("btn-secondary", "No, keep it", () => { drawNext(); buttons.lastElementChild.focus(); });
  buttons.replaceChildren(
    make("b", "sure", "Are you sure you want to cancel?"), button("btn-dark", "Yes, cancel it", () => once(cancel)), keep);
  keep.focus(); // the safe answer
}

// Signed out meanwhile, or gone. Otherwise the message says what went wrong, and they can try again.
async function explain(reply) {
  if (reply.status === 401) return askWho(reply.message);
  if (reply.status === 404) await load();
  showError(reply.message);
}

async function cancel() {
  showError(null);
  const visit = mine.next, reply = await call("POST", `visits/${visit.id}/cancel`);
  if (!reply.ok) return explain(reply);
  drawTop("Cancelled", "Your visit is cancelled", visit.was,
    button("btn-primary", "Undo, keep my visit", () => once(() => undo(visit))),
    link("btn-secondary", "Book another visit", "/talk?need=book&from=visits"));
  $("before").hidden = true;
  focusTop();
}

async function undo(visit) {
  showError(null);
  const reply = await call("POST", `visits/${visit.id}/restore`);
  if (!reply.ok) {
    if (reply.status === 409) buttons.firstElementChild.remove(); // it can't work next time either
    return explain(reply);
  }
  await load();
  focusTop();
}

function drawMore() {
  $("later-visits").hidden = !mine.later.length;
  $("later").replaceChildren(...mine.later.map((visit) => {
    const line = make("li");
    line.append(make("b", "", visit.date), ` with ${visit.doctor}`);
    return line;
  }));
  $("earlier").hidden = !mine.earlier.length;
  $("no-earlier").hidden = Boolean(mine.earlier.length);
  $("earlier").tBodies[0].replaceChildren(...mine.earlier.map((visit) => {
    const row = make("tr"), date = make("th", "", visit.date);
    date.scope = "row";
    row.append(date, make("td", "", visit.reason), make("td", "", visit.doctor));
    return row;
  }));
  for (const box of boxes) box.checked = mine.reminders[box.name];
  $("saved").textContent = "";
}

// ---------- Reminders ----------

let saving = Promise.resolve(); // in the order they were pressed

for (const box of boxes) {
  box.addEventListener("change", () => {
    const choices = Object.fromEntries(boxes.map((each) => [each.name, each.checked]));
    saving = saving.then(async () => {
      const reply = await call("PUT", "reminders", choices);
      if (reply.status === 401) return askWho(reply.message);
      if (reply.ok) mine.reminders = choices;
      else for (const each of boxes) each.checked = mine.reminders[each.name]; // show what is really saved
      $("saved").textContent = reply.ok ? "Saved." : "Sorry, that wasn't saved. Please try again.";
    });
  });
}

// ---------- Start ----------

// Coming back with the Back button, look again: they may have signed out.
addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
once(load);
