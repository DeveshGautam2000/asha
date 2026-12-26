// The Talk screen. The server decides every step; this only draws it and sends back the answer.

const $ = (id) => document.getElementById(id);
const step = $("step"), answers = $("answers"), error = $("error"), wait = $("wait");
const who = $("who"), ownWords = $("own-words"), message = $("message");

const STEP_NAMES = ["", "who you are", "which clinic", "pick a time", "check and book"];
// These steps have one main button and one other. The rest are lists to choose from.
const MAIN_AND_OTHER = ["confirm", "cancel", "done", "gone", "answer"];
const TIPS = [
  "Bring a photo ID, your insurance card and a list of your medicines.",
  "Parking is free in the garage next to the main entrance.",
];
const ARROW = '<svg class="arrow" width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 11h14M12 5l6 6-6 6"/></svg>';
const TIMEOUT_MS = 60000, WAIT_MS = 400, SLOW_MS = 4000;

let screen = null; // the last reply
let busy = false;

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(className, text, onClick) {
  const element = make("button", className, text);
  element.type = "button";
  element.addEventListener("click", onClick);
  return element;
}

function show(element, text) {
  element.textContent = text ?? "";
  element.hidden = !text;
}

// ---------- Drawing a step ----------

function drawSteps() {
  const number = screen.step_number;
  $("steps").hidden = !number;
  $("step-name").textContent = number ? `Step ${number} of 4: ${STEP_NAMES[number]}` : "";
  document.querySelectorAll(".step-bar i").forEach((bar, index) => {
    bar.className = index + 1 < number ? "past" : index + 1 === number ? "now" : "";
  });
}

function choose(choice) {
  return () => send("/api/talk", { choice: choice.id });
}

function card(choice) {
  const element = button("card", "", choose(choice));
  const words = make("span");
  words.append(make("b", "", choice.label), choice.hint ?? "");
  element.append(words);
  element.insertAdjacentHTML("beforeend", ARROW);
  return element;
}

function row(...items) {
  const element = make("div", "row");
  element.append(...items);
  return element;
}

function drawDays() {
  const days = screen.days.map((day) => {
    const element = make("div", "day");
    const times = row(...day.slots.map((slot) => {
      const time = button("btn btn-primary time", slot.label, choose(slot));
      time.setAttribute("aria-label", `${day.label} at ${slot.label}`);
      return time;
    }));
    element.append(make("h2", "", day.label), times);
    return element;
  });
  const others = screen.choices.map((choice) =>
    button(`btn btn-secondary ${choice.id === "none" ? "btn-quiet" : ""}`, choice.label, choose(choice)));
  const list = make("div", "days");
  list.append(...days, row(...others));
  return [list];
}

function link(className, text, href) {
  const element = make("a", className, text);
  element.href = href;
  return element;
}

function drawAnswers() {
  if (screen.step === "time") return drawDays();
  if (MAIN_AND_OTHER.includes(screen.step)) {
    const buttons = screen.choices.map((choice, index) =>
      button(`btn btn-${index ? "secondary" : "primary"} ${screen.step === "done" ? "" : "btn-large"}`, choice.label, choose(choice)));
    if (screen.step !== "done") return [row(...buttons)];
    const tips = make("ul", "tips");
    tips.append(...TIPS.map((tip) => make("li", "", tip)));
    return [tips, row(...buttons, link("btn btn-secondary", "See my visits", "/visits"))];
  }
  if (screen.ended) {
    if (screen.step === "staff") return [];
    if (screen.step === "sos") return [row(...screen.choices.map((choice) => button("btn btn-secondary btn-long", choice.label, choose(choice))))];
    return [row(button("btn btn-primary", "Start again", startAgain), link("btn btn-secondary", "Go to the home page", "/"))];
  }
  const cards = make("div", "choices");
  cards.append(...screen.choices.map(card));
  return [cards];
}

const PARTS = [["who", "Who"], ["clinic", "Clinic"], ["doctor", "Doctor"], ["when", "Day and time"]];

function drawVisit() {
  $("visit").replaceChildren(...PARTS.map(([part, name]) => {
    const value = screen?.visit[part];
    const element = make("div");
    element.append(make("dt", "", name), make("dd", value ? "" : "not-yet", value?.replace(/ (?=[AP]M$)/, "\u00a0") ?? "Not chosen yet"));
    if (screen?.visit.can_change.includes(part)) {
      const change = button("link", "Change", () => {
        if (part === "who") who.reset();  // the next person must not see these details
        send("/api/talk", { choice: `change-${part}` });
      });
      change.setAttribute("aria-label", `Change ${name.toLowerCase()}`);
      const cell = make("dd", "change");
      cell.append(change);
      element.append(cell);
    }
    return element;
  }));
}

function drawSaid() {
  $("said").replaceChildren(...screen.said.map(({ who, text }) => {
    const line = make("p");
    line.append(make("b", "", `${who}:`), ` ${text}`);
    return line;
  }));
  $("said").scrollTop = $("said").scrollHeight;
}

function draw(typed) {
  drawVisit();
  drawSaid();
  drawSteps();
  $("back").hidden = !screen.can_go_back;
  $("done").hidden = !screen.done;
  $("done").querySelector("span").textContent = screen.done ?? "";
  show($("line"), screen.line);
  show($("help"), screen.help);
  step.dataset.step = screen.step;

  const asksWho = screen.step === "id";
  answers.replaceChildren(...(asksWho ? [] : drawAnswers()));
  who.hidden = !asksWho;
  // The message goes next to what needs changing.
  if (asksWho) who.querySelector("button").before(error);
  else answers.before(error);
  showError(screen.error);

  ownWords.hidden = !screen.can_type;
  message.placeholder = screen.step === "time" ? "For example, Thursday morning" : "For example, I need a check-up";
  $("person").disabled = screen.ended && screen.step !== "sos";

  // Keep keyboard users where they were typing, or put them at the start of the new step.
  if (typed && screen.can_type) message.focus();
  else step.focus({ preventScroll: true });
  scrollTo({ top: 0 });
}

function showError(text) {
  show(error, text);
  // Mark only the box the message is about.
  $("name").setAttribute("aria-invalid", /\bname\b/.test(text ?? ""));
  $("birthdate").setAttribute("aria-invalid", /date of birth/.test(text ?? ""));
}

// ---------- Talking to the server ----------

function setBusy(on) {
  busy = on;
  document.querySelector(".talk").setAttribute("aria-busy", on);
}

async function send(url, body, typed = false) {
  if (busy) return;
  setBusy(true);
  showError(null);
  const stop = new AbortController();
  const timers = [
    setTimeout(() => stop.abort(), TIMEOUT_MS),
    setTimeout(() => { wait.textContent = "One moment."; }, WAIT_MS),
    setTimeout(() => { wait.textContent = "Still checking, thanks for waiting."; }, SLOW_MS),
  ];
  let reply = null;
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // The turn stops an answer from counting twice if it has to be sent again.
      body: JSON.stringify({ call_id: screen?.call_id ?? null, turn: screen?.turn ?? null, ...body }),
      signal: stop.signal,
    });
    if (response.ok) reply = await response.json();
  } catch {
    // No connection, or no answer in time. Handled below, like any other failure.
  }
  timers.forEach(clearTimeout);
  wait.textContent = "";
  setBusy(false);

  if (reply) {
    screen = reply;
    if (!screen.error) message.value = "";
    draw(typed);
  } else {
    if (!screen) show($("line"), "Asha isn't answering");
    showError("Sorry, something went wrong. Please try again, or call 555-0142.");
    error.append(" ", button("link", "Try again", () => send(url, body, typed)));
  }
}

function startAgain() {
  screen = null;
  $("name").value = $("birthdate").value = message.value = "";
  send("/api/talk", {});
}

// ---------- Start ----------

drawVisit();
document.querySelector(".said").addEventListener("toggle", () => { $("said").scrollTop = $("said").scrollHeight; });
$("back").addEventListener("click", () => send("/api/talk/back", {}));
$("person").addEventListener("click", () => send("/api/talk", { choice: "person" }));
ownWords.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = message.value.trim();
  if (text) send("/api/talk", { text }, true);
});
who.addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("name").value.trim(), birthdate = $("birthdate").value.trim();
  if (name && birthdate) return send("/api/talk", { text: `${name}, ${birthdate}` });
  // An empty box is a slip, so it doesn't use up a try.
  showError(name ? "Please enter your date of birth, for example 14 March 1988." : "Please enter your first and last name.");
  $(name ? "birthdate" : "name").focus();
});

// The home page's choices open /talk?need=book, change, question or person.
// Links on My visits add from=visits, and the visit to move.
const opened = new URLSearchParams(location.search), need = opened.get("need");
if (location.search) history.replaceState(null, "", location.pathname); // so refreshing doesn't ask again
send("/api/talk", {
  ...(need && { choice: need.slice(0, 64) }),
  ...(opened.get("from") === "visits" && { from_visits: true, visit: Number.parseInt(opened.get("visit"), 10) || null }),
});
