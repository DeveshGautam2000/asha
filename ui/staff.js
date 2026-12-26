// On every staff page.

const signOut = document.getElementById("sign-out");

signOut.addEventListener("click", async () => {
  signOut.disabled = true;
  const response = await fetch("/api/staff/sign-out", { method: "POST" }).catch(() => null);
  // 401 means the session had already ended.
  if (response?.ok || response?.status === 401) return location.replace("/staff/sign-in");
  signOut.disabled = false;
  signOut.textContent = "Couldn't sign out. Try again";
});

// Coming back with the Back button, check again: they may have signed out.
addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
