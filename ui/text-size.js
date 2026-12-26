// "Larger text" on the Talk page. Loaded before the page is drawn, so the size never jumps.

(() => {
  const KEY = "asha-larger-text", page = document.documentElement, button = document.getElementById("text-size");

  function apply(larger) {
    page.classList.toggle("larger-text", larger);
    button.textContent = larger ? "Normal text" : "Larger text";
  }

  function remembered() {
    try { return localStorage.getItem(KEY) === "yes"; } catch { return false; } // the browser may block storage
  }

  apply(remembered());
  button.addEventListener("click", () => {
    const larger = !page.classList.contains("larger-text");
    apply(larger);
    try { localStorage.setItem(KEY, larger ? "yes" : "no"); } catch { /* it still works until the page closes */ }
  });
})();
