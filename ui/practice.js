// The Tests page: how the practice calls went, and running them again.

const $ = (id) => document.getElementById(id);
const EVERY_MS = 1000; // while they run
const SHOWN_RUNS = 8;
const CELLS = { pass: ["pass", ""], fail: ["fail", "\u00d7"], "not run": ["unrun", "\u2013"] };

let tests = null;
let latest = 0, timer = 0; // so a slow reply can't replace a newer one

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
    const response = await fetch(`/api/staff/tests${path}`, { ...options, signal: AbortSignal.timeout(15000) });
    if (response.status === 401) location.replace("/staff/sign-in?next=/staff/tests");
    return { ok: response.ok, data: await response.json().catch(() => null) };
  } catch {
    return { ok: false, data: null };
  }
}

function showProblem(text) {
  setText($("problem"), text ?? "");
  $("problem").hidden = !text;
}

async function refresh() {
  const number = ++latest;
  clearTimeout(timer);
  const reply = await send("");
  if (number !== latest) return;
  if (reply.ok) {
    tests = reply.data;
    draw();
    showProblem(tests.problem);
  } else showProblem("Sorry, the results didn't load. Trying again.");
  if (!reply.ok || tests.running) timer = setTimeout(refresh, reply.ok ? EVERY_MS : 5000);
}

function draw() {
  const { running, rows, failure } = tests;
  setText($("title"), tests.title);
  let status = tests.status;
  if (running) status = running.total ? `Practice call ${Math.min(running.done + 1, running.total)} of ${running.total}` : "Getting ready.";
  setText($("status"), status);
  drawButtons();
  $("table").hidden = $("key").hidden = !rows.length;
  $("rows").replaceChildren(...rows.map(drawRow));
  $("failure").hidden = !failure;
  if (failure) drawFailure(failure);
}

// Not "disabled", which would drop the keyboard focus. A press while they run does nothing.
function drawButtons() {
  const { running, rows, can_use_ai: ai } = tests;
  $("run").hidden = false;
  $("ai-note").hidden = !ai;
  for (const button of [$("run"), $("run-ai")]) button.setAttribute("aria-disabled", Boolean(running));
  setText($("run"), running && !running.real_ai ? "Running" : rows.length ? "Run them again" : "Run them");
  setText($("run-ai"), running?.real_ai ? "Running" : "Use the real AI");
}

function drawRow({ name, should, runs }) {
  const row = make("tr"), head = make("th", "", name), last = make("td"), cells = make("div", "runs");
  head.scope = "row";
  const count = (kind) => runs.filter((run) => run === kind).length, skipped = count("not run");
  cells.setAttribute("role", "img");
  cells.setAttribute("aria-label", `Last ${runs.length} runs: ${count("pass")} passed, ${count("fail")} failed${skipped ? `, ${skipped} not run` : ""}. The newest ${{ pass: "passed", fail: "failed" }[runs.at(-1)] ?? "didn't run"}.`);
  for (let empty = runs.length; empty < SHOWN_RUNS; empty += 1) cells.append(make("i"));
  cells.append(...runs.map((run) => make("i", ...CELLS[run])));
  last.append(cells);
  row.append(head, make("td", "", should), last);
  return row;
}

function drawFailure(failure) {
  const list = (id, lines) => $(id).replaceChildren(...lines.map((line) => make("li", "", line)));
  setText($("failure-title"), `\u201c${failure.name}\u201d went wrong`);
  setText($("times"), failure.times);
  list("said", failure.said.map((line) => `\u201c${line}\u201d`));
  setText($("should"), `${failure.should}.`);
  list("expected", failure.expected);
  list("actual", failure.actual);
  setText($("command"), `uv run python evals/run_evals.py --offline --only "${failure.name.toLowerCase()}"`);
}

async function run(realAi) {
  if (!tests || tests.running) return;
  tests.running = { done: 0, total: 0, real_ai: realAi };
  showProblem(null);
  draw();
  const reply = await send("/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ real_ai: realAi }) });
  await refresh();
  if (!reply.ok) showProblem(typeof reply.data?.detail === "string" ? reply.data.detail : "Sorry, they couldn't be started. Please try again.");
}

$("run").addEventListener("click", () => run(false));
$("run-ai").addEventListener("click", () => run(true));
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
