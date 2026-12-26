// The Calls page: today's conversations, and how long Asha took over each reply.

const $ = (id) => document.getElementById(id);
const EVERY_MS = 10000;
const WIDEST = 172, FULL_BAR_MS = 2150; // slower calls shrink every bar to fit

let calls = [], onlySent = false;
let selected = new URLSearchParams(location.search).get("call"); // the Diary links to one call
let shown = null; // the call on the right
let latest = 0, latestCall = 0; // so a slow reply can't replace a newer one

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

async function send(path, options) {
  try {
    const response = await fetch(`/api/staff/calls${path}`, { ...options, signal: AbortSignal.timeout(15000) });
    if (response.status === 401) location.replace(`/staff/sign-in?next=${encodeURIComponent("/staff/calls")}`);
    return { ok: response.ok, status: response.status, data: await response.json().catch(() => null) };
  } catch {
    return { ok: false, status: 0, data: null };
  }
}

// ---------- The list ----------

async function refresh() {
  const number = ++latest;
  const reply = await send("");
  if (number !== latest) return;
  $("again").hidden = reply.ok;
  if (!reply.ok) return setText($("list-note"), "Sorry, the calls didn't load. Please try again.");
  calls = reply.data;
  if (!selected && calls.length) selected = calls[0].id;
  drawList();
  // Read an open call again only while it is still going.
  if (selected && (shown?.id !== selected || shown.live)) await openCall(selected);
}

function drawList() {
  const sent = calls.filter((call) => call.sent_to_staff), listed = onlySent ? sent : calls;
  setText($("all"), `All ${calls.length}`);
  setText($("sent"), `Sent to staff ${sent.length}`);
  $("all").setAttribute("aria-pressed", !onlySent);
  $("sent").setAttribute("aria-pressed", onlySent);
  setText($("list-note"), listed.length ? "" : calls.length ? "No calls were sent to staff today." : "No calls yet today.");
  const key = JSON.stringify([listed, selected]);
  if ($("list").dataset.shown === key) return;
  $("list").dataset.shown = key;
  const focused = document.activeElement?.dataset?.call;
  $("list").replaceChildren(...listed.map((call) => {
    const row = make("button", "call-row"), what = make("span");
    row.type = "button";
    row.dataset.call = call.id;
    row.setAttribute("aria-pressed", call.id === selected);
    what.append(make("b", "", call.name), make("span", "", call.result));
    row.append(make("span", "", call.at), what, make("span", "", call.length));
    row.addEventListener("click", () => choose(call.id));
    return row;
  }));
  if (focused) $("list").querySelector(`[data-call="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

async function choose(id) {
  selected = id;
  history.replaceState(null, "", `?call=${encodeURIComponent(id)}`);
  drawList();
  await openCall(id);
  // On a phone the call is further down the page.
  if (selected === id && matchMedia("(max-width: 900px)").matches) $("call").scrollIntoView({ behavior: "smooth" });
}

function filter(sentOnly) {
  onlySent = sentOnly;
  const listed = sentOnly ? calls.filter((call) => call.sent_to_staff) : calls;
  if (listed.length && !listed.some((call) => call.id === selected)) {
    selected = listed[0].id;
    history.replaceState(null, "", `?call=${encodeURIComponent(selected)}`);
    openCall(selected);
  }
  drawList();
}

// ---------- One call ----------

async function openCall(id) {
  const number = ++latestCall;
  const reply = await send(`/${encodeURIComponent(id)}`);
  if (number !== latestCall) return;
  $("call").hidden = false;
  $("talk").hidden = !reply.ok;
  if (!reply.ok) {
    shown = null;
    setText($("title"), reply.status === 404 ? "That call isn't saved" : "That call didn't load");
    return setText($("about"), reply.status === 404 ? "Calls from before this page was built weren't kept." : "Trying again in a moment.");
  }
  const changed = shown?.id !== id;
  shown = reply.data;
  setText($("title"), shown.title);
  setText($("about"), shown.about);
  drawTurns();
  drawRating(changed ? "" : undefined);
}

function drawTurns() {
  const key = JSON.stringify(shown.turns);
  if ($("turns").dataset.shown === key) return;
  $("turns").dataset.shown = key;
  const slowest = Math.max(FULL_BAR_MS, ...shown.turns.map((turn) => (turn.think_ms ?? 0) + (turn.tool_ms ?? 0)));
  $("turns").replaceChildren(...shown.turns.map((turn) => {
    const row = make("li", turn.is_asha ? "" : "patient");
    row.append(make("span", "", turn.who), make("span", "words", turn.text));
    if (turn.think_ms !== null) row.append(timing(turn, slowest));
    return row;
  }));
}

function timing({ think_ms: think, tool_ms: tool }, slowest) {
  const box = make("span", "timing");
  for (const [name, ms] of [["think", think], ["tool", tool]]) {
    const bar = make("i", name);
    bar.style.width = `${ms ? Math.max(Math.round((ms / slowest) * WIDEST), 1) : 0}px`;
    bar.setAttribute("aria-hidden", true);
    box.append(bar);
  }
  box.append(make("span", "", length(think + tool)));
  if (tool) box.append(make("span", "sr-only", `, ${length(tool)} of it waiting for the clinic system`));
  return box;
}

function length(ms) {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function drawRating(note) {
  setText($("question"), shown.live ? "You can rate this call when it's finished." : "Did Asha handle this well?");
  $("good").hidden = $("bad").hidden = shown.live;
  $("good").setAttribute("aria-pressed", shown.rating === "good");
  $("bad").setAttribute("aria-pressed", shown.rating === "bad");
  if (note !== undefined) setText($("note"), note);
}

async function rate(rating) {
  const { id } = shown;
  $("good").disabled = $("bad").disabled = true;
  const reply = await send(`/${encodeURIComponent(id)}/rating`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rating }),
  });
  $("good").disabled = $("bad").disabled = false;
  if (shown?.id !== id) return;
  if (reply.ok) shown.rating = rating;
  const problem = typeof reply.data?.detail === "string" ? reply.data.detail : "Sorry, that wasn't saved. Please try again.";
  drawRating(reply.ok ? reply.data.note : problem);
  if (document.activeElement === document.body) $(rating).focus(); // disabling the button dropped it
}

$("all").addEventListener("click", () => filter(false));
$("sent").addEventListener("click", () => filter(true));
$("again").addEventListener("click", refresh);
$("good").addEventListener("click", () => rate("good"));
$("bad").addEventListener("click", () => rate("bad"));

async function keepUpToDate() {
  if (!document.hidden) await refresh();
  setTimeout(keepUpToDate, EVERY_MS);
}

document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
keepUpToDate();
