const $ = (id) => document.getElementById(id);

function render(state) {
  $("status").textContent = state.status || "idle";
  $("discovered").textContent = state.discovered ?? 0;
  $("scraped").textContent = state.scraped ?? 0;
  $("queued").textContent = state.queued ?? 0;
  $("failed").textContent = state.failed ?? 0;
  $("message").textContent = state.error || state.lastMessage || "Ready";
  $("current").textContent = state.currentProfile ? `Current: ${state.currentProfile}` : "";
  const active = state.status === "running" || state.status === "paused" || state.status === "stopping";
  $("start").disabled = active;
  $("pause").disabled = state.status !== "running";
  $("resume").disabled = state.status !== "paused";
  $("stop").disabled = !active;
}

async function command(type) {
  const response = await chrome.runtime.sendMessage({ type });
  if (response?.state) render(response.state);
  if (response?.error) $("message").textContent = response.error;
}

$("start").addEventListener("click", () => command("start"));
$("pause").addEventListener("click", () => command("pause"));
$("resume").addEventListener("click", () => command("resume"));
$("stop").addEventListener("click", () => command("stop"));
chrome.runtime.onMessage.addListener((message) => {
  if (message.type === "state") render(message.state);
});
chrome.runtime.sendMessage({ type: "getState" }).then((response) => render(response.state));
