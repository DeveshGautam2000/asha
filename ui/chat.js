const log = document.getElementById("log");
const form = document.getElementById("form");
const input = document.getElementById("msg");
const callId = crypto.randomUUID();

function addLine(name, text) {
  const line = document.createElement("p");
  line.textContent = `${name}: ${text}`;
  log.append(line);
}

async function ask(url, body) {
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ call_id: callId, ...body }),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    addLine("Asha", (await response.json()).message.text);
  } catch {
    addLine("Asha", "Something went wrong. Please try again.");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  addLine("You", text);
  ask("/chat", { text, slot_id: null });
});

ask("/chat/reset", {});
