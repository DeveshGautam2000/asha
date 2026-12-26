const $ = (id) => document.getElementById(id);
const talk = $("talk"), scroll = $("scroll"), log = $("log"), choices = $("choices");
const form = $("form"), input = $("msg"), send = $("send"), week = $("week");

const SPECIALTIES = { primary_care: "Primary care", orthopedics: "Orthopedics" };
const LABELS = { open: "Open", held: "Held for you", mine: "Your visit" };
const FIRST_HOUR = 8, LAST_HOUR = 17;
const TIMEOUT_MS = 60000;

let callId;
let request = null; // the one in progress, if any
let ended = false;
let diary = null;
let canPick = false; // true only while Asha is asking for a time

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// ---------- Conversation ----------

// Lines stay in the page and only change style, so screen readers announce each one once.
function addLine(name, text, note) {
  log.querySelector(".now")?.classList.remove("now");
  const line = make("div", name === "You" ? "line you" : "line now");
  line.append(make("span", "name", name), make("span", "text", text.replace(/ (?=[AP]M\b)/g, "\u00a0")));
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
  drawDiary();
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

  $("clinician").textContent = diary ? diary.clinician : "Clinic diary";
  $("about").textContent = diary
    ? `${SPECIALTIES[diary.specialty]}, ${weekTitle(monday, new Date(monday.getTime() + 4 * 86400000))}. Grey times are taken.`
    : "Open times appear here once Asha looks them up";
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
startOver();
