// The staff sign-in page.

const $ = (id) => document.getElementById(id);
const form = $("sign-in"), email = $("email"), password = $("password"), error = $("error"), submit = $("submit");
const FAILED = "Sorry, something went wrong. Please try again.";

function showPassword(shown) {
  password.type = shown ? "text" : "password";
  $("show").textContent = shown ? "Hide" : "Show";
  $("show").setAttribute("aria-label", shown ? "Hide password" : "Show password");
}

// Mark only the boxes the message is about.
function showError(text, ...boxes) {
  error.textContent = text ?? "";
  error.hidden = !text;
  for (const box of [email, password]) box.setAttribute("aria-invalid", boxes.includes(box));
  boxes[0]?.focus();
}

$("show").addEventListener("click", () => showPassword(password.type === "password"));

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  // An empty box is a slip, so it doesn't use up a try.
  if (!email.value.trim()) return showError("Please enter your work email.", email);
  if (!password.value) return showError("Please enter your password.", password);

  showPassword(false);
  showError(null);
  submit.disabled = true;
  let response = null, message = FAILED;
  try {
    response = await fetch("/api/staff/sign-in", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email.value, password: password.value }), signal: AbortSignal.timeout(30000),
    });
    if (response.ok) return location.replace(form.dataset.next);
    const { detail } = await response.json();
    if (typeof detail === "string") message = detail;
  } catch { /* the message already says so */ }
  submit.disabled = false;
  if (response?.status === 401) {
    password.value = "";
    showError(message, password, email);
  } else showError(message);
});

// Coming back with the Back button, start again: they may be signed in already.
addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
