// The Answers page: questions Asha had no answer to, and what it can already say.

const $ = (id) => document.getElementById(id);
const MOST_WORDS = 30;
const COUNTS = ["", "this question", "these two questions", "these three questions", "these four questions", "these five questions", "these six questions", "these seven questions", "these eight questions", "these nine questions"];

let missing = [], known = [];
let selected = null; // the question being answered
const drafts = new Map(); // what is typed but not saved, by question, so that looking elsewhere loses nothing
let latest = 0; // so a slow reply can't replace a newer one

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

async function send(options) {
  try {
    const response = await fetch("/api/staff/answers", { ...options, signal: AbortSignal.timeout(30000) });
    if (response.status === 401) location.replace("/staff/sign-in?next=/staff/answers");
    return { ok: response.ok, data: await response.json().catch(() => null) };
  } catch {
    return { ok: false, data: null };
  }
}

const savedAnswer = (question) => known.find((each) => each.question === question)?.answer ?? "";
const countWords = (text) => text.split(/\s+/).filter(Boolean).length;

async function refresh() {
  const number = ++latest;
  const reply = await send();
  if (number !== latest) return;
  $("problem").hidden = $("again").hidden = reply.ok;
  if (!reply.ok) return;
  ({ missing, known } = reply.data);
  $("work").hidden = false;
  drawLists();
  if (selected === null) choose((missing[0] ?? known[0]).question);
  else if (!drafts.has(selected)) showAnswer(); // someone else may have changed it
}

// ---------- The lists ----------

function drawLists() {
  const focused = document.activeElement?.dataset?.question, count = missing.length;
  $("head").textContent = count ? `Asha had no answer to ${COUNTS[count] ?? `these ${count} questions`}` : "Asha has an answer for everything asked";
  $("key").hidden = !count;
  $("missing").replaceChildren(...missing.map(({ question, times }) => {
    const row = pickButton("gap", question, () => choose(question, true));
    row.append(make("b", "", times), make("span", "sr-only", times === 1 ? " time asked: " : " times asked: "), make("span", "", question));
    return row;
  }));
  $("known").replaceChildren(...known.map(({ question, answer }) => {
    const row = pickButton("known-row", question, () => {
      choose(question);
      $("answer").focus(); // also brings it into view
    });
    row.append(make("b", "", question), make("span", "", answer), make("span", "edit", "Edit"));
    return row;
  }));
  markChosen();
  if (focused) document.querySelector(`[data-question="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

function pickButton(className, question, onClick) {
  const button = make("button", className);
  button.type = "button";
  button.dataset.question = question;
  button.addEventListener("click", onClick);
  return button;
}

function markChosen() {
  for (const row of document.querySelectorAll("[data-question]")) row.setAttribute("aria-pressed", row.dataset.question === selected);
}

// ---------- One answer ----------

function choose(question, scroll = false) {
  selected = question;
  $("question").textContent = question;
  $("note").textContent = "";
  showAnswer();
  markChosen();
  // On a phone the answer is further down the page.
  if (scroll && matchMedia("(max-width: 900px)").matches) $("editor").scrollIntoView({ behavior: "smooth" });
}

function showAnswer() {
  const text = drafts.get(selected) ?? savedAnswer(selected);
  if ($("answer").value !== text) $("answer").value = text;
  showCount();
}

function showCount() {
  const words = countWords($("answer").value);
  $("count").textContent = words > MOST_WORDS ? `${words} words. Keep it to ${MOST_WORDS} so people don't interrupt.` : `${words} of ${MOST_WORDS} words`;
}

$("answer").addEventListener("input", () => {
  if ($("answer").value === savedAnswer(selected)) drafts.delete(selected);
  else drafts.set(selected, $("answer").value);
  $("note").textContent = "";
  showCount();
});

$("editor").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("save").disabled) return;
  const question = selected, typed = $("answer").value, words = countWords(typed);
  if (!words) {
    $("note").textContent = "Write an answer first.";
    return $("answer").focus();
  }
  if (words > MOST_WORDS) return $("answer").focus(); // the count says what is wrong
  $("save").disabled = true;
  $("note").textContent = "Saving.";
  const reply = await send({ method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question, answer: typed }) });
  $("save").disabled = false;
  if (document.activeElement === document.body) $("save").focus(); // disabling it dropped the focus
  if (reply.ok && drafts.get(question) === typed) drafts.delete(question); // unless they typed on
  if (reply.ok) await refresh();
  if (selected !== question) return;
  const problem = typeof reply.data?.detail === "string" ? reply.data.detail : "Sorry, that wasn't saved. Please try again.";
  $("note").textContent = reply.ok ? reply.data.note : problem;
});

$("again").addEventListener("click", refresh);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
