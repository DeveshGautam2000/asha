// The Diary page: four doctors for one day.

const $ = (id) => document.getElementById(id);
const HOURS = ["8:00", "9:00", "10:00", "11:00", "12:00", "1:00", "2:00", "3:00", "4:00"];
const LABELS = { open: "open times", asha: "booked by Asha", staff: "booked by staff" };
const HINT = "Choose a time to see who booked it.";

let diary = null, kind = "", picked = null; // the id of the chosen time
let latest = 0; // so a slow reply can't replace a newer one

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

// Rows and columns count from 1. The first of each holds the names and the hours.
function place(element, column, row, rows = 1) {
  element.style.gridColumn = column;
  element.style.gridRow = `${row} / span ${rows}`;
  return element;
}

async function load(date) {
  const number = ++latest;
  $("diary").setAttribute("aria-busy", true);
  let response = null, data = null;
  try {
    response = await fetch(`/api/staff/diary${date ? `?date=${encodeURIComponent(date)}` : ""}`, { signal: AbortSignal.timeout(30000) });
    data = await response.json();
  } catch { /* handled below */ }
  if (number !== latest) return;
  $("diary").setAttribute("aria-busy", false);
  if (response?.status === 401) return location.replace("/staff/sign-in?next=/staff/diary");
  $("again").hidden = Boolean(response?.ok && data);
  if (!response?.ok || !data) {
    $("again").onclick = () => load(date);
    $("picked").textContent = typeof data?.detail === "string" ? data.detail : "Sorry, the diary didn't load. Please try again.";
    return;
  }
  diary = data;
  history.replaceState(null, "", `?date=${diary.date}`); // so reloading stays on this day
  draw();
}

function draw() {
  $("title").textContent = diary.title;
  document.title = `${diary.title} - Diary - Asha`;
  drawDays();
  drawGrid();
  drawPicked();
}

function drawDays() {
  let days = [...document.querySelectorAll("[data-day]")];
  if (!days.length) {
    days = diary.days.map(() => button("day-button", "", (event) => go(event.currentTarget.dataset.day)));
    $("last-week").before(...days);
  }
  days.forEach((each, number) => {
    each.dataset.day = diary.days[number].date;
    each.textContent = diary.days[number].label;
    each.setAttribute("aria-pressed", diary.days[number].date === diary.date);
  });
}

function go(date) {
  if (diary && date !== diary.date) picked = null;
  load(date);
}

function drawGrid() {
  const focused = document.activeElement?.dataset?.time;
  const lines = HOURS.map((hour, number) => place(make("div", "hour", hour), "1 / -1", number * 2 + 2, 2));
  const lunch = place(make("div", "lunch", "Closed for lunch"), "2 / -1", 10, 2);
  const doctors = diary.doctors.map((doctor, number) => {
    const group = make("div", "doctor"), name = place(make("h2", "", doctor.name), number + 2, 1);
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", `${doctor.name}, ${doctor.specialty}`);
    name.append(make("span", "", doctor.specialty));
    group.append(name, ...doctor.times.map((time) => {
      const block = place(button(`block block-${time.kind}`, "", () => pick(time.id)), number + 2, time.row + 2, time.rows);
      block.dataset.time = time.id;
      block.dataset.kind = time.kind;
      if (time.rows === 1) block.classList.add("block-short");
      block.append(make("b", "", time.name), make("span", "", time.time));
      return block;
    }));
    return group;
  });
  $("grid").replaceChildren(...lines, lunch, ...doctors);
  if (focused) $("grid").querySelector(`[data-time="${focused}"]`)?.focus({ preventScroll: true });
}

function pick(id) {
  picked = id;
  drawPicked();
}

// What is chosen and what is faded, without drawing the page again.
function drawPicked() {
  const time = diary.doctors.flatMap((doctor) => doctor.times).find((each) => each.id === picked);
  $("picked").textContent = time?.about ?? (diary.doctors.some((doctor) => doctor.times.length) ? HINT : "There are no times on this day yet.");
  $("review").hidden = !time?.call_id;
  if (time?.call_id) $("review").href = `/staff/calls?call=${encodeURIComponent(time.call_id)}`;
  for (const block of document.querySelectorAll(".block")) {
    block.setAttribute("aria-pressed", Number(block.dataset.time) === picked);
    block.classList.toggle("faded", kind !== "" && block.dataset.kind !== kind);
  }
  for (const each of $("kinds").children) {
    const { kind: shows } = each.dataset;
    each.setAttribute("aria-pressed", shows === kind);
    if (shows) {
      const count = diary.counts[shows];
      each.lastElementChild.textContent = `${count} ${shows === "open" && count === 1 ? "open time" : LABELS[shows]}`;
    }
  }
}

for (const each of $("kinds").children) {
  each.addEventListener("click", () => {
    kind = each.dataset.kind;
    if (diary) drawPicked();
  });
}
$("last-week").addEventListener("click", () => diary && go(diary.last_week));
$("next-week").addEventListener("click", () => diary && go(diary.next_week));
// Asha may have booked something while this tab was in the background.
document.addEventListener("visibilitychange", () => { if (!document.hidden && diary) load(diary.date); });
load(new URLSearchParams(location.search).get("date"));
