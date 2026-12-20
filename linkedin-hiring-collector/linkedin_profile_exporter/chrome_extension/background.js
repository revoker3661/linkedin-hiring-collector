const BRIDGE_URL = "http://127.0.0.1:8765";
const STORAGE_KEY = "linkedinProfileExporterState";
const DISCOVERY_KEY = "linkedinProfileExporterDiscovery";
const SCRAPE_TIMEOUT_MS = 30000;

const DEFAULT_STATE = {
  status: "idle",
  runId: "",
  runDirectory: "",
  searchTabId: null,
  workerTabId: null,
  searchQuery: "",
  queries: [],
  discovered: 0,
  queued: 0,
  scraped: 0,
  failed: 0,
  currentProfile: "",
  searchDone: false,
  paused: false,
  processing: false,
  queue: [],
  processedUrls: [],
  error: "",
  discoveryFlushed: false,
  startedAt: "",
  finishedAt: "",
  lastMessage: "Ready"
};

let state = { ...DEFAULT_STATE };
let scrapeTimer = null;

async function loadState() {
  const saved = await chrome.storage.local.get(STORAGE_KEY);
  state = { ...DEFAULT_STATE, ...(saved[STORAGE_KEY] || {}) };
  return state;
}

async function saveState() {
  await chrome.storage.local.set({ [STORAGE_KEY]: state });
  chrome.runtime.sendMessage({ type: "state", state }).catch(() => {});
}

async function bridge(path, payload) {
  const response = await fetch(`${BRIDGE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!response.ok) {
    throw new Error(`Bridge ${path} returned HTTP ${response.status}`);
  }
  return response.json();
}

async function writeDiscovered(profiles) {
  try {
    return await bridge("/discovered", { run_id: state.runId, profiles });
  } catch (error) {
    // Keep an already-running older bridge usable after an extension update.
    // Older bridge versions cannot upsert a queued row: defer the seed and let
    // the normal profile-detail request write the complete row instead.
    if (!/HTTP 404/.test(error.message || "")) throw error;
    state.lastMessage = "Older bridge detected; saving rows after profile details";
    return { accepted: 0, compatibility_fallback: true, deferred: true };
  }
}

function addProfilesToQueue(profiles) {
  const known = new Set(state.queue.map((item) => item.profile_url));
  let added = 0;
  for (const profile of profiles || []) {
    if (!profile?.profile_url || known.has(profile.profile_url)) continue;
    known.add(profile.profile_url);
    state.queue.push(profile);
    added += 1;
  }
  state.discovered = state.queue.length;
  state.queued = state.queue.filter((item) => !state.processedUrls.includes(item.profile_url)).length;
  return added;
}

async function flushPersistedDiscovery() {
  if (!state.runId) return 0;
  const stored = await chrome.storage.local.get(DISCOVERY_KEY);
  const payload = stored[DISCOVERY_KEY];
  let profiles = [];
  if (payload?.run_id === state.runId && Array.isArray(payload.profiles)) {
    profiles = payload.profiles;
  } else if (!state.discoveryFlushed) {
    // The old extension may have already removed its outbox after a failed
    // 404. The durable queue in state is still authoritative.
    profiles = state.queue || [];
  }
  if (!profiles.length) return 0;
  await writeDiscovered(profiles);
  const added = addProfilesToQueue(profiles);
  state.discoveryFlushed = true;
  state.error = "";
  await chrome.storage.local.remove(DISCOVERY_KEY);
  await saveState();
  return added;
}

function isSupportedProfilePage(url) {
  return Boolean(url && (
    /linkedin\.com\/search\/results\/people\//i.test(url) ||
    /linkedin\.com\/groups\/[^/]+\/members\/?(?:\?|$)/i.test(url)
  ));
}

function searchQueryFromUrl(url) {
  try {
    return new URL(url).searchParams.get("keywords") || "";
  } catch (_) {
    return "";
  }
}

async function sendToTab(tabId, message, attempts = 6) {
  let lastError;
  for (let index = 0; index < attempts; index += 1) {
    try {
      return await chrome.tabs.sendMessage(tabId, message);
    } catch (error) {
      lastError = error;
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
  }
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (error) {
    throw error || lastError || new Error("Could not reach LinkedIn tab");
  }
}

async function startRun(tab) {
  await loadState();
  if (!tab || !isSupportedProfilePage(tab.url)) {
    throw new Error("Open a LinkedIn People search or Group members page before clicking Start.");
  }
  if (state.status === "running" || state.status === "paused") {
    throw new Error("A profile export is already running.");
  }
  const startedAt = new Date().toISOString();
  const session = await bridge("/session/start", {
    source: "chrome_extension",
    search_url: tab.url,
    started_at: startedAt
  });
  state = {
    ...DEFAULT_STATE,
    status: "running",
    runId: session.run_id,
    runDirectory: session.run_directory,
    searchTabId: tab.id,
    searchQuery: searchQueryFromUrl(tab.url),
    startedAt,
    lastMessage: "Collecting profile cards"
  };
  await chrome.storage.local.remove(DISCOVERY_KEY);
  await saveState();
  await sendToTab(tab.id, { type: "startSearch", runId: state.runId });
  return state;
}

async function finishRun(finalStatus = "completed") {
  if (!state.runId) return;
  state.status = finalStatus;
  state.finishedAt = new Date().toISOString();
  state.currentProfile = "";
  state.processing = false;
  state.lastMessage = finalStatus === "completed" ? "Completed" : "Stopped";
  if (scrapeTimer !== null) {
    clearTimeout(scrapeTimer);
    scrapeTimer = null;
  }
  let finalized = false;
  try {
    await bridge("/session/finish", {
      run_id: state.runId,
      status: finalStatus,
      finished_at: state.finishedAt,
      discovered: state.discovered,
      scraped: state.scraped,
      failed: state.failed
    });
    state.error = "";
    finalized = true;
  } catch (error) {
    state.error = error.message;
  }
  if (state.workerTabId !== null) {
    chrome.tabs.remove(state.workerTabId).catch(() => {});
  }
  state.workerTabId = null;
  if (finalized) {
    const stored = await chrome.storage.local.get(DISCOVERY_KEY);
    if (stored[DISCOVERY_KEY]?.run_id === state.runId) await chrome.storage.local.remove(DISCOVERY_KEY);
  }
  await saveState();
}

async function failCurrentProfile(reason) {
  await loadState();
  if (!state.processing || !state.currentProfile || !state.runId) return;
  const profileUrl = state.currentProfile;
  if (state.processedUrls.includes(profileUrl)) return;
  if (scrapeTimer !== null) {
    clearTimeout(scrapeTimer);
    scrapeTimer = null;
  }
  try {
    await bridge("/profile", {
      run_id: state.runId,
      profile: {
        profile_url: profileUrl,
        search_query: state.searchQuery,
        scrape_status: "error",
        scrape_error: reason
      }
    });
  } catch (error) {
    state.error = error.message;
  }
  state.processedUrls.push(profileUrl);
  state.failed += 1;
  state.processing = false;
  state.currentProfile = "";
  state.queued = state.queue.filter((item) => !state.processedUrls.includes(item.profile_url)).length;
  state.lastMessage = `Skipped one profile: ${reason}`;
  await saveState();
  await processNext();
}

async function processNext() {
  await loadState();
  if (!(state.status === "running" || state.status === "stopping") || state.paused || state.processing) return;
  const next = state.queue.find((item) => !state.processedUrls.includes(item.profile_url));
  if (!next) {
    if (state.searchDone) await finishRun(state.status === "stopping" ? "stopped" : "completed");
    else {
      state.queued = 0;
      await saveState();
    }
    return;
  }
  state.processing = true;
  state.currentProfile = next.profile_url;
  state.queued = state.queue.filter((item) => !state.processedUrls.includes(item.profile_url)).length;
  await saveState();
  if (state.workerTabId === null) {
    const tab = await chrome.tabs.create({ url: next.profile_url, active: false });
    state.workerTabId = tab.id;
    await saveState();
  } else {
    await chrome.tabs.update(state.workerTabId, { url: next.profile_url });
  }
}

async function stopRun() {
  await loadState();
  if (state.searchTabId !== null) {
    sendToTab(state.searchTabId, { type: "stopSearch" }).catch(() => {});
  }
  state.status = "stopping";
  state.paused = false;
  state.searchDone = true;
  state.lastMessage = "Scrolling stopped; saving discovered profiles";
  await saveState();
  try {
    await flushPersistedDiscovery();
    await finishRun("stopped");
  } catch (error) {
    state.error = `Could not finalize stopped run: ${error.message}`;
    await saveState();
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    await loadState();
    if (message.type === "getState") {
      sendResponse({ state: { ...state } });
      if (state.status === "stopping") {
        (async () => {
          try {
            await flushPersistedDiscovery();
            await finishRun("stopped");
          } catch (error) {
            state.error = `Discovery recovery failed: ${error.message}`;
            await saveState();
          }
        })();
      }
      return;
    }
    if (message.type === "start") {
      const tab = await chrome.tabs.query({ active: true, currentWindow: true }).then((tabs) => tabs[0]);
      sendResponse({ state: await startRun(tab) });
      return;
    }
    if (message.type === "pause") {
      state.paused = true;
      state.status = "paused";
      state.lastMessage = "Paused";
      if (state.searchTabId !== null) sendToTab(state.searchTabId, { type: "pauseSearch" }).catch(() => {});
      await saveState();
      sendResponse({ state });
      return;
    }
    if (message.type === "resume") {
      state.paused = false;
      state.status = "running";
      state.lastMessage = "Resumed";
      if (state.searchTabId !== null) sendToTab(state.searchTabId, { type: "resumeSearch" }).catch(() => {});
      await saveState();
      await processNext();
      sendResponse({ state });
      return;
    }
    if (message.type === "stop") {
      await stopRun();
      sendResponse({ state });
      return;
    }
    if (message.type === "profilesFound") {
      if (sender.tab?.id !== state.searchTabId || state.status === "idle") {
        sendResponse({ ok: false });
        return;
      }
      if (message.runId && message.runId !== state.runId) {
        sendResponse({ ok: false, error: "Stale run" });
        return;
      }
      const incoming = message.profiles || [];
      const known = new Set(state.queue.map((item) => item.profile_url));
      const fresh = incoming.filter((profile) => profile?.profile_url && !known.has(profile.profile_url));
      if (fresh.length) {
        try {
          await writeDiscovered(fresh);
          state.error = "";
        } catch (error) {
          state.error = `Discovery write failed: ${error.message}`;
        }
      }
      addProfilesToQueue(incoming);
      state.lastMessage = `Discovered ${state.discovered} profiles`;
      await saveState();
      await processNext();
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "searchProgress") {
      state.lastMessage = message.message || state.lastMessage;
      await saveState();
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "searchComplete") {
      try {
        await flushPersistedDiscovery();
      } catch (error) {
        state.error = `Final discovery write failed: ${error.message}`;
      }
      state.searchDone = true;
      state.lastMessage = message.stop_reason || "Search complete";
      await saveState();
      if (state.status === "stopping") await finishRun("stopped");
      else await processNext();
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "profileData") {
      if (sender.tab?.id !== state.workerTabId || !state.runId) {
        sendResponse({ ok: false });
        return;
      }
      const profile = message.profile || {};
      if (!state.processing || state.processedUrls.includes(profile.profile_url)) {
        sendResponse({ ok: true, duplicate: true });
        return;
      }
      if (scrapeTimer !== null) {
        clearTimeout(scrapeTimer);
        scrapeTimer = null;
      }
      profile.search_query = profile.search_query || state.searchQuery;
      try {
        await bridge("/profile", { run_id: state.runId, profile });
        if (!state.processedUrls.includes(profile.profile_url)) {
          state.processedUrls.push(profile.profile_url);
          if (profile.scrape_status === "error") state.failed += 1;
          else state.scraped += 1;
        }
      } catch (error) {
        state.failed += 1;
        state.error = error.message;
      }
      state.processing = false;
      state.currentProfile = "";
      state.queued = state.queue.filter((item) => !state.processedUrls.includes(item.profile_url)).length;
      state.lastMessage = `Processed ${state.scraped} profiles`;
      await saveState();
      await processNext();
      sendResponse({ ok: true });
      return;
    }
    sendResponse({ ok: false, error: "Unknown message" });
  })().catch((error) => {
    state.error = error.message;
    state.lastMessage = "Error";
    saveState();
    sendResponse({ ok: false, error: error.message });
  });
  return true;
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status !== "complete") return;
  (async () => {
    await loadState();
    if (tabId !== state.workerTabId || !state.processing || state.paused) return;
    setTimeout(() => {
      sendToTab(tabId, { type: "scrapeProfile" }).catch((error) => {
        failCurrentProfile(`Could not start profile scrape: ${error.message}`);
      });
      if (scrapeTimer !== null) clearTimeout(scrapeTimer);
      const expectedProfile = state.currentProfile;
      scrapeTimer = setTimeout(
        async () => {
          await loadState();
          if (state.currentProfile === expectedProfile && state.processing) {
            await failCurrentProfile("Profile page did not return data within 30 seconds");
          }
        },
        SCRAPE_TIMEOUT_MS,
      );
    }, 700);
  })();
});

chrome.tabs.onRemoved.addListener((tabId) => {
  (async () => {
    await loadState();
    if (tabId === state.workerTabId && state.status === "running") {
      state.workerTabId = null;
      state.processing = false;
      state.error = "Profile worker tab was closed";
      await saveState();
      await processNext();
    }
  })();
});
