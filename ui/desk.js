// The Front desk page. It asks for news every 5 seconds, and only touches what changed, so that the selection,
// the keyboard focus and any selected text stay where they are.

const $ = (id) => document.getElementById(id);
const EVERY_MS = 5000;
const NUMBERS = ["Nobody", "One person", "Two people", "Three people", "Four people", "Five people", "Six people", "Seven people", "Eight people", "Nine people"];
const COUNTS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];

const cards = new Map(); // a button for each person, by id
let people = [], fetchedAt = 0;
let selected = null; // the id of the chosen person
let problem = null; // why the last button press didn't work, and for whom
let latest = 0; // so a slow reply can't replace a newer one

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

// Replace a list only when what it shows has changed.
function setList(element, data, draw) {
  const key = JSON.stringify(data);
  if (element.dataset.shown === key) return;
  element.dataset.shown = key;
  element.replaceChildren(...data.flatMap(draw));
}

async function call(method, path) {
  try {
    const response = await fetch(`/api/staff/${path}`, { method, signal: AbortSignal.timeout(15000) });
    if (response.status === 401) location.replace("/staff/sign-in?next=/staff");
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    return { ok: response.ok, data };
  } catch {
    return { ok: false, data: null };
  }
}

// ---------- News ----------

async function refresh() {
  const number = ++latest;
  const [desk, live] = await Promise.all([
    call("GET", `handoffs${selected === null ? "" : `?selected=${selected}`}`), call("GET", "live"),
  ]);
  if (number !== latest) return;
  $("stale").hidden = desk.ok;
  if (desk.ok) {
    people = desk.data.people;
    fetchedAt = performance.now();
    const count = desk.data.waiting;
    setText($("head"), `${NUMBERS[count] ?? `${count} people`} ${count > 1 ? "are" : "is"} waiting for you`);
    setText($("as-of"), `${desk.data.now}.${count > 1 ? " Most urgent first." : ""}`);
    document.title = `${count ? `(${count}) ` : ""}Front desk - Asha`;
    if (!people.some((person) => person.id === selected)) selected = people[0]?.id ?? null;
    drawPeople();
    drawPerson();
  }
  if (live.ok) drawLive(live.data);
}

// ---------- The list ----------

function waited(person) {
  const seconds = Math.floor(person.waited_seconds + (performance.now() - fetchedAt) / 1000);
  const minutes = Math.floor(seconds / 60), hours = Math.floor(minutes / 60);
  if (hours >= 48) return `${Math.floor(hours / 24)} days`;
  if (hours >= 1) return hours === 1 ? "1 hour" : `${hours} hours`;
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function newCard(id) {
  const card = make("button", "person");
  card.type = "button";
  card.append(make("b", "name"), make("b", "waited"), make("span", "why"), make("span", "unit"));
  card.addEventListener("click", () => {
    selected = id;
    problem = null;
    drawPeople();
    drawPerson();
    // On a phone the details are further down the page.
    if (matchMedia("(max-width: 900px)").matches) $("person").scrollIntoView({ behavior: "smooth" });
  });
  return card;
}

function drawPeople() {
  const focused = document.activeElement;
  for (const [id, card] of cards) {
    if (people.some((person) => person.id === id)) continue;
    card.remove();
    cards.delete(id);
  }
  people.forEach((person, place) => {
    if (!cards.has(person.id)) cards.set(person.id, newCard(person.id));
    const card = cards.get(person.id), [name, , why, unit] = card.children;
    setText(name, person.name);
    setText(why, person.why);
    setText(unit, person.taken_by ? "" : "waiting");
    card.classList.toggle("urgent", person.urgent && !person.taken_by);
    card.setAttribute("aria-pressed", person.id === selected);
    if ($("people").children[place] !== card) $("people").insertBefore(card, $("people").children[place] ?? null);
  });
  drawWaits();
  if (focused !== document.activeElement && focused.isConnected) focused.focus({ preventScroll: true }); // moving a card drops it
}

function drawWaits() {
  for (const person of people) {
    const text = person.taken_by === "you" ? "Yours" : person.taken_by ? "Taken" : waited(person);
    setText(cards.get(person.id).children[1], text);
  }
}

// ---------- One person ----------

function drawPerson() {
  const person = people.find((each) => each.id === selected);
  $("person").hidden = !person;
  if (!person) return;
  const { taken_by: taker } = person, mine = taker === "you";
  setText($("title"), person.title);
  setText($("summary"), person.summary);
  setText($("take"), mine ? "You have this one" : taker ? `${taker} has this one` : person.action);
  $("take").disabled = Boolean(taker);
  $("take").className = `btn ${taker ? "btn-done" : person.urgent ? "btn-urgent" : "btn-primary"}`;
  $("undo").hidden = !mine;
  let note = "";
  if (problem?.id === person.id) note = problem.text;
  else if (!person.phone) note = "Asha doesn't have their phone number.";
  else if (mine) note = `Call them on ${person.phone}.`;
  setText($("note"), note);
  setList($("facts"), person.facts, ({ label, value }) => {
    const row = make("div"), shown = make("dd");
    if (label === "Phone" && person.phone) {
      const link = make("a", "", value);
      link.href = `tel:${value.replace(/[^\d+]/g, "")}`;
      shown.append(link);
    } else shown.textContent = value;
    row.append(make("dt", "", label), shown);
    return row;
  });
  setList($("said"), person.said, ({ who, text }) => {
    const row = make("div", who === "Asha" ? "" : "patient");
    row.append(make("dt", "", who), make("dd", "", text));
    return row;
  });
}

async function press(action, next) {
  const id = selected;
  if (id === null) return;
  $("take").disabled = $("undo").disabled = true;
  const reply = await call("POST", `handoffs/${id}/${action}`);
  const text = typeof reply.data?.detail === "string" ? reply.data.detail : "Sorry, that didn't work. Please try again.";
  problem = reply.ok ? null : { id, text };
  $("undo").disabled = $("take").disabled = false;
  await refresh();
  drawPerson();
  // The pressed button is now disabled or hidden, so move the focus on, unless they have gone elsewhere.
  if (reply.ok && selected === id && [document.body, $("take"), $("undo")].includes(document.activeElement)) $(next).focus();
}

$("take").addEventListener("click", () => press("take", "undo"));
$("undo").addEventListener("click", () => press("release", "take"));

// ---------- Live calls ----------

function drawLive(live) {
  const count = live.length;
  setText($("live-title"), `Asha is on ${COUNTS[count] ?? count} ${count === 1 ? "call" : "calls"} now`);
  setList($("live"), live, ({ what, step, position, steps }) => {
    const row = make("li"), bars = make("span", "bars");
    bars.setAttribute("aria-hidden", true);
    for (let bar = 1; bar <= steps; bar += 1) bars.append(make("i", bar < position ? "past" : bar === position ? "now" : ""));
    row.append(make("b", "", what), bars, make("span", "", step));
    return row;
  });
}

// ---------- Start ----------

async function keepUpToDate() {
  if (!document.hidden) await refresh();
  setTimeout(keepUpToDate, EVERY_MS);
}

document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
setInterval(drawWaits, 1000);
keepUpToDate();
