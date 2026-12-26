const $ = (id) => document.getElementById(id);
const talk = $("talk"), scroll = $("scroll"), log = $("log"), choices = $("choices");
const form = $("form"), input = $("msg"), send = $("send"), week = $("week");

const SPECIALTIES = { primary_care: "Primary care", orthopedics: "Orthopedics" };
const LABELS = { open: "Open", held: "Held for you", mine: "Your visit" };
const IDENTITY = { verified: "Verified", failed_once: "Failed once", not_verified: "Not verified" };
// The steps of each path, and which one is current at each point in the call.
const PATHS = {
  none: ["Greeting", "Need"],
  new_appointment: ["Greeting", "Need", "Identity", "Specialty", "Time", "Confirm", "Anything else"],
  change_cancel: ["Greeting", "Need", "Identity", "Find visit", "Change", "Anything else"],
  faq: ["Greeting", "Need", "Answer", "Anything else"],
  human: ["Greeting", "Need", "Staff"],
};
const STEP_NAMES = {
  need: "Need", identity: "Identity", specialty: "Specialty", choose_time: "Time", find_visit: "Find visit",
  change_visit: "Change",
  confirm: "Confirm", anything_else: "Anything else", staff: "Staff",
};
const FIRST_HOUR = 8, LAST_HOUR = 17;
const TIMEOUT_MS = 60000;

let callId;
let request = null; // the one in progress, if any
let ended = false;
let diary = null;
let canPick = false; // true only while Asha is asking for a time
let progress = null; // the "state" of Asha's last reply
let toolCalls = [];
let showLog = false;

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// ---------- Conversation ----------

// Stops a line from breaking inside "Tue 5 Jan" or "10:00 AM".
function keepTogether(text) {
  return text
    .replace(/\b(Mon|Tue|Wed|Thu|Fri) (\d{1,2}) (?=[A-Z][a-z]{2}\b)/g, "$1\u00a0$2\u00a0")
    .replace(/ (?=[AP]M\b)/g, "\u00a0");
}

// Lines stay in the page and only change style, so screen readers announce each one once.
function addLine(name, text, note) {
  log.querySelector(".now")?.classList.remove("now");
  const line = make("div", name === "You" ? "line you" : "line now");
  line.append(make("span", "name", name), make("span", "text", keepTogether(text)));
  if (note) line.append(make("p", "note", note));
  log.append(line);
  scroll.scrollTop = scroll.scrollHeight;
  return line;
}

function showChoices(items) {
  choices.replaceChildren(...items.map(({ label, onClick }) => {
    const button = make("button", "", label);
    button.type = "button";
    button.addEventListener("click", onClick);
    return button;
  }));
}

// Buttons disappear once used. Don't leave keyboard users at the top of the page.
function keepFocus() {
  if (document.activeElement !== document.body || !navigator.userActivation.hasBeenActive) return;
  const opensKeyboard = matchMedia("(pointer: coarse)").matches;
  (ended || opensKeyboard ? scroll : input).focus({ preventScroll: true });
}

function showReply(reply) {
  ended = reply.state.ended;
  talk.classList.toggle("emergency", reply.state.emergency);
  addLine("Asha", reply.message.text, reply.message.note);
  showChoices(reply.quick_replies.map((choice) => ({
    label: choice.label,
    onClick: () => say(choice.label, choice.slot_id),
  })));
  if (ended && form.contains(document.activeElement)) scroll.focus({ preventScroll: true });
  input.disabled = send.disabled = ended;
  input.placeholder = ended ? "This call has ended" : "Or type your reply";
  diary = reply.diary;
  canPick = reply.state.step === "choose_time" && !ended;
  progress = reply.state;
  toolCalls.push(...reply.tool_calls);
  drawDiary();
  drawLog();
  drawSteps();
}

async function ask(url, body) {
  request?.abort();
  const mine = request = new AbortController();
  const timer = setTimeout(() => mine.abort(), TIMEOUT_MS);
  showChoices([]);
  drawDiary();
  const waiting = addLine("Asha", "One moment.");
  keepFocus();

  let reply = null;
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ call_id: callId, ...body }),
      signal: mine.signal,
    });
    if (response.ok) reply = await response.json();
  } catch {
    // No connection, or no answer in time. Handled below, like any other failure.
  }
  clearTimeout(timer);
  if (request !== mine) return; // "Start over" was pressed meanwhile
  request = null;
  waiting.remove();

  if (reply) {
    showReply(reply);
  } else {
    const problem = addLine("Asha", "Sorry, something went wrong.");
    showChoices([{
      label: "Try again",
      onClick: () => {
        problem.remove();
        ask(url, body);
      },
    }]);
    drawDiary();
  }
  keepFocus();
}

function say(raw, slotId = null) {
  const text = raw.trim();
  if (!text || request || ended) return;
  addLine("You", text);
  // On phones the diary is below the conversation, so go back up to see the answer.
  scrollTo({ top: 0 });
  ask("/chat", { text, slot_id: slotId });
}

function startOver() {
  callId = crypto.randomUUID(); // a new id, so a late reply can't touch the new call
  log.replaceChildren();
  talk.classList.remove("emergency");
  ended = false;
  diary = null;
  canPick = false;
  progress = null;
  toolCalls = [];
  drawLog();
  drawSteps();
  input.value = "";
  input.disabled = send.disabled = false;
  input.placeholder = "Or type your reply";
  ask("/chat/reset", {});
}

// ---------- Diary ----------

// Clinic times have no time zone. Reading them as UTC keeps them exactly as written.
const parse = (text) => new Date(`${text.length > 10 ? text : `${text}T00:00`}Z`);
const format = (date, options) => new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options }).format(date);
const clock = (hour, minute) => `${((hour + 11) % 12) + 1}:${String(minute).padStart(2, "0")}`;

function weekTitle(monday, friday) {
  const sameYear = monday.getUTCFullYear() === friday.getUTCFullYear();
  const sameMonth = sameYear && monday.getUTCMonth() === friday.getUTCMonth();
  const from = format(monday, {
    day: "numeric",
    ...(sameMonth ? {} : { month: "long" }),
    ...(sameYear ? {} : { year: "numeric" }),
  });
  return `${from} to ${format(friday, { day: "numeric", month: "long", year: "numeric" })}`;
}

function drawBlock(block) {
  const start = parse(block.start);
  const hour = start.getUTCHours(), minute = start.getUTCMinutes();
  const time = clock(hour, minute);
  const day = format(start, { weekday: "short" });
  const element = make(block.status === "open" ? "button" : "div", `block ${block.status}`);
  const row = (hour - FIRST_HOUR) * 2 + minute / 30 + 2;
  element.style.gridArea = `${row} / ${start.getUTCDay() + 1} / span ${block.minutes / 30}`;
  if (block.status === "taken") return element;

  const fullTime = `${format(start, { weekday: "long", day: "numeric", month: "long" })}, ${time} ${hour < 12 ? "AM" : "PM"}`;
  element.append(make("span", "hidden", `${fullTime}, `));
  const shown = make("strong", "", time);
  shown.setAttribute("aria-hidden", "true");
  element.append(shown, make("span", "", LABELS[block.status]));
  if (block.status === "open") {
    element.type = "button";
    element.disabled = !canPick || request !== null;
    element.addEventListener("click", () => say(`${day} ${time}`, block.slot_id));
  }
  return element;
}

function drawDiary() {
  const parts = [];
  for (let hour = FIRST_HOUR; hour < LAST_HOUR; hour++) {
    const line = make("div", "hour", clock(hour, 0));
    line.style.gridRow = (hour - FIRST_HOUR) * 2 + 2;
    parts.push(line);
  }
  const monday = diary && parse(diary.week_start);
  ["Mon", "Tue", "Wed", "Thu", "Fri"].forEach((name, index) => {
    const date = monday && new Date(monday.getTime() + index * 86400000);
    const heading = make("div", "day", date ? `${name} ${date.getUTCDate()}` : name);
    const column = make("div", "column");
    heading.style.gridColumn = column.style.gridColumn = index + 2;
    parts.push(heading, column);
  });
  parts.push(make("div", "lunch", "Closed for lunch"));
  if (diary) parts.push(...diary.blocks.map(drawBlock));
  week.replaceChildren(...parts);

  drawHeading();
}

function drawHeading() {
  $("toggle").textContent = showLog ? "Back to diary" : "Agent log";
  $("diary").hidden = showLog;
  $("agent-log").hidden = !showLog;
  if (showLog) {
    $("clinician").textContent = "Agent log";
    $("about").textContent = "What Asha knows and what it has done";
    return;
  }
  const monday = diary && parse(diary.week_start);
  $("clinician").textContent = diary ? diary.clinician : "Clinic diary";
  $("about").textContent = diary
    ? `${SPECIALTIES[diary.specialty]}, ${weekTitle(monday, new Date(monday.getTime() + 4 * 86400000))}. Grey times are taken.`
    : "Open times appear here once Asha looks them up";
}

// ---------- Agent log and progress ----------

function heldTime() {
  const held = diary?.blocks.find((block) => block.status === "held");
  if (!held) return "None";
  const start = parse(held.start), hour = start.getUTCHours();
  const day = `${format(start, { weekday: "short" })} ${format(start, { day: "numeric", month: "short" })}`;
  return `${day} at ${clock(hour, start.getUTCMinutes())} ${hour < 12 ? "AM" : "PM"}`;
}

function drawLog() {
  const rows = [
    ["Identity", IDENTITY[progress?.identity ?? "not_verified"], ""],
    ["Specialty", diary ? SPECIALTIES[diary.specialty] : "Not set", ""],
    ["Time held", heldTime(), ""],
    ...toolCalls.map((call) => [call.name, call.result, String(call.latency_ms)]),
  ];
  $("rows").replaceChildren(...rows.map((cells) => {
    const row = make("li");
    row.append(...cells.map((text) => make("span", "", text)));
    return row;
  }));
}

function drawSteps() {
  const { path, step } = progress ?? { path: "none", step: "need" };
  const steps = PATHS[path];
  // Moving a visit picks and confirms a time inside "Change".
  const name = path === "change_cancel" && ["choose_time", "confirm"].includes(step) ? "Change" : STEP_NAMES[step];
  const current = step === "ended" ? steps.length : steps.indexOf(name);
  $("steps").replaceChildren(...steps.map((label, index) => {
    const item = make("li", index < current ? "done" : index === current ? "current" : "", label);
    if (index === current) item.setAttribute("aria-current", "step");
    if (index < current) item.append(make("span", "hidden", ", done"));
    return item;
  }));
}

// ---------- Start ----------

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!input.value.trim() || request || ended) return;
  const text = input.value;
  input.value = "";
  say(text);
});
$("restart").addEventListener("click", startOver);
$("toggle").addEventListener("click", () => {
  showLog = !showLog;
  drawHeading();
});
startOver();
