(() => {
  const CARD_SELECTOR = "div[role='listitem']";
  const PROFILE_RE = /(?:^|\/)in\/[^/?#]+/i;
  const END_CONFIRMATIONS = 5;
  const GROWTH_TIMEOUT = 4000;
  const DISCOVERY_KEY = "linkedinProfileExporterDiscovery";
  let searchRunning = false;
  let paused = false;
  let stopRequested = false;
  let activeRunId = "";
  let lastPersistedCount = 0;

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const normalize = (text) => (text || "").replace(/\s+/g, " ").trim();
  const linkHref = (link) => link?.getAttribute("href") || link?.href || "";
  const isProfileLink = (link) => PROFILE_RE.test(linkHref(link));

  function canonicalProfileUrl(value) {
    try {
      const url = new URL(value, location.origin);
      if (!/(^|\.)linkedin\.com$/i.test(url.hostname)) return "";
      if (!/^\/in\//i.test(url.pathname)) return "";
      return `https://www.linkedin.com${url.pathname.replace(/\/$/, "")}`;
    } catch (_) {
      return "";
    }
  }

  function searchCards() {
    const listCards = Array.from(document.querySelectorAll(CARD_SELECTOR)).filter((card) =>
      Array.from(card.querySelectorAll("a[href]")).some(isProfileLink)
    );
    if (listCards.length) return listCards;
    const fallback = [];
    const seen = new Set();
    for (const link of Array.from(document.querySelectorAll("a[href]"))) {
      if (!isProfileLink(link)) continue;
      const card = link.closest("li, article, [data-view-name*='member'], [data-view-name*='entity']") || link.parentElement || link;
      if (!seen.has(card)) {
        seen.add(card);
        fallback.push(card);
      }
    }
    return fallback;
  }

  function captureProfiles() {
    const results = [];
    for (const card of searchCards()) {
      const link = Array.from(card.querySelectorAll("a[href]")).find(isProfileLink);
      const profileUrl = canonicalProfileUrl(linkHref(link));
      if (!profileUrl) continue;
      const label = normalize(link?.innerText || link?.getAttribute("aria-label") || "");
      results.push({
        profile_url: profileUrl,
        name: (label || normalize((card.innerText || "").split("\n")[0])).slice(0, 240),
        search_card_text: normalize(card.innerText || "").slice(0, 4000)
      });
    }
    return results;
  }

  function compactProfiles(profiles) {
    return profiles.map((profile) => ({
      profile_url: profile.profile_url,
      name: profile.name || "",
      search_card_text: profile.search_card_text || "",
      scrape_status: "queued"
    }));
  }

  async function publishProfiles(seen, force = false) {
    if (!activeRunId || (!force && seen.size === lastPersistedCount)) return;
    const profiles = compactProfiles(Array.from(seen.values()));
    lastPersistedCount = seen.size;
    await chrome.storage.local.set({
      [DISCOVERY_KEY]: { run_id: activeRunId, profiles, saved_at: new Date().toISOString() }
    }).catch(() => {});
    chrome.runtime.sendMessage({
      type: "profilesFound",
      runId: activeRunId,
      profiles
    }).catch(() => {});
  }

  function scrollRoot(element) {
    const isScrollable = (node) => {
      if (!node) return false;
      const style = getComputedStyle(node);
      return /(auto|scroll|overlay)/.test(style.overflowY || "") && node.scrollHeight > node.clientHeight + 40;
    };
    let root = element?.parentElement;
    while (root && root !== document.body && !isScrollable(root)) root = root.parentElement;
    return root && root !== document.body ? root : (document.scrollingElement || document.documentElement);
  }

  function scrollOnce() {
    const cards = searchCards();
    if (!cards.length) return { beforeTop: 0, afterTop: 0, beforeHeight: 0, afterHeight: 0, bottomGap: 0, atBottom: true };
    const last = cards[cards.length - 1];
    last.scrollIntoView({ block: "nearest" });
    const root = scrollRoot(last);
    const beforeTop = root.scrollTop;
    const beforeHeight = root.scrollHeight;
    const clientHeight = root.clientHeight || window.innerHeight;
    root.scrollBy({ top: Math.max(360, Math.min(1000, Math.round(clientHeight * 0.78))), behavior: "smooth" });
    const label = `${root === document.scrollingElement ? "document" : "element"}:${root.tagName.toLowerCase()}:${root.getAttribute("role") || ""}:${root.getAttribute("data-testid") || ""}`;
    return { beforeTop, beforeHeight, rootLabel: label, root };
  }

  function scrollMetrics(root) {
    const top = root.scrollTop;
    const height = root.scrollHeight;
    const clientHeight = root.clientHeight || window.innerHeight;
    const bottomGap = Math.max(0, height - clientHeight - top);
    return { top, height, bottomGap, atBottom: bottomGap <= 80 };
  }

  async function waitWhilePaused() {
    while (paused && !stopRequested) await sleep(300);
  }

  async function collectSearch(runId = "") {
    if (searchRunning) return;
    searchRunning = true;
    activeRunId = runId;
    lastPersistedCount = 0;
    paused = false;
    stopRequested = false;
    const seen = new Map();
    let stableChecks = 0;
    let noGrowthChecks = 0;
    let lastTail = [];
    let lastFinalTop = null;
    let lastHeight = null;
    let noCardsChecks = 0;
    let stopReason = "safety_limit";
    try {
      for (let cycle = 1; cycle <= 250 && !stopRequested; cycle += 1) {
        await waitWhilePaused();
        const initial = captureProfiles();
        if (initial.length === 0 && seen.size === 0) {
          noCardsChecks += 1;
          chrome.runtime.sendMessage({ type: "searchProgress", message: "Waiting for LinkedIn profile cards..." }).catch(() => {});
          if (noCardsChecks >= 15) {
            stopReason = "no_profile_cards";
            break;
          }
          await sleep(1000);
          continue;
        }
        noCardsChecks = 0;
        for (const profile of initial) seen.set(profile.profile_url, profile);
        await publishProfiles(seen);
        const beforeCount = seen.size;
        const tailBefore = Array.from(seen.keys()).slice(-3);
        const scroll = scrollOnce();
        if (scroll.root) {
          await sleep(350);
          const deadline = Date.now() + GROWTH_TIMEOUT;
          while (Date.now() < deadline && !stopRequested) {
            await waitWhilePaused();
            const found = captureProfiles();
            for (const profile of found) seen.set(profile.profile_url, profile);
            if (seen.size > beforeCount) break;
            await sleep(450);
          }
        }
        const foundAfter = captureProfiles();
        for (const profile of foundAfter) seen.set(profile.profile_url, profile);
        await publishProfiles(seen);
        const gained = seen.size - beforeCount;
        const metrics = scroll.root ? scrollMetrics(scroll.root) : { top: 0, height: 0, bottomGap: 0, atBottom: true };
        const tailAfter = Array.from(seen.keys()).slice(-3);
        const heightStable = Math.abs(metrics.height - (scroll.beforeHeight || metrics.height)) <= 2;
        const tailStable = tailBefore.length > 0 && JSON.stringify(tailBefore) === JSON.stringify(tailAfter);
        const sameFinal = lastFinalTop !== null && Math.abs(metrics.top - lastFinalTop) <= 2 && Math.abs(metrics.height - (lastHeight ?? metrics.height)) <= 2 && JSON.stringify(tailAfter) === JSON.stringify(lastTail);
        if (gained === 0 && metrics.atBottom && tailStable) noGrowthChecks += 1; else noGrowthChecks = 0;
        if (gained === 0 && metrics.atBottom && heightStable && tailStable) stableChecks = sameFinal ? stableChecks + 1 : 1; else stableChecks = 0;
        lastFinalTop = metrics.top;
        lastHeight = metrics.height;
        lastTail = tailAfter;
        chrome.runtime.sendMessage({ type: "searchProgress", message: `Found ${seen.size} profiles. End checks ${stableChecks}/${END_CONFIRMATIONS}` }).catch(() => {});
        if (stableChecks >= END_CONFIRMATIONS) { stopReason = "feed_exhausted"; break; }
        if (noGrowthChecks >= END_CONFIRMATIONS * 2) { stopReason = "bounded_no_growth"; break; }
      }
    } finally {
      await publishProfiles(seen, true);
      searchRunning = false;
      chrome.runtime.sendMessage({ type: "searchComplete", runId: activeRunId, stop_reason: stopReason, profiles: seen.size }).catch(() => {});
    }
  }

  async function scrapeProfile() {
    const main = document.querySelector("main") || document.body;
    const sections = Array.from(main.querySelectorAll("section")).map((section) => ({
      heading: normalize(section.querySelector("h2, h3")?.innerText || ""),
      text: normalize(section.innerText || "")
    })).filter((item) => item.text);
    let contactInfo = "";
    const contact = Array.from(document.querySelectorAll("a,button")).find((element) => /^contact info$/i.test(normalize(element.innerText || "")));
    if (contact) {
      try {
        contact.click();
        await sleep(500);
        contactInfo = normalize(document.querySelector("[role='dialog']")?.innerText || "");
        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      } catch (_) {}
    }
    const profileUrl = canonicalProfileUrl(location.href);
    const profileText = normalize(main.innerText || "");
    const emailCandidates = profileText.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) || [];
    const h1 = main.querySelector("h1");
    const intro = normalize(h1?.parentElement?.parentElement?.innerText || "");
    const name = normalize(h1?.innerText || "");
    const introLines = intro.split(/\n+/).map(normalize).filter(Boolean);
    const navigationNoise = new Set(["message", "connect", "follow", "more", "contact info"]);
    const headline = introLines.find((line) => line.toLowerCase() !== name.toLowerCase() && !navigationNoise.has(line.toLowerCase())) || "";
    const location = introLines.find((line) => /india|delhi|mumbai|bengaluru|bangalore|hyderabad|pune|chennai|noida/i.test(line)) || "";
    const sectionText = (prefixes) => sections
      .filter((section) => prefixes.some((prefix) => section.heading.toLowerCase().startsWith(prefix)))
      .map((section) => section.text)
      .filter(Boolean)
      .join("\n\n");
    const connections = (profileText.match(/([\d,.]+)\+?\s+connections?/i) || ["", ""])[1];
    const followers = (profileText.match(/([\d,.]+)\+?\s+followers?/i) || ["", ""])[1];
    chrome.runtime.sendMessage({
      type: "profileData",
      profile: {
        profile_url: profileUrl,
        name,
        headline,
        location,
        intro_text: intro,
        about: sectionText(["about"]),
        experience: sectionText(["experience"]),
        education: sectionText(["education"]),
        skills: sectionText(["skill"]),
        profile_text: profileText,
        profile_sections_json: JSON.stringify(sections),
        contact_info: contactInfo,
        email_candidates: Array.from(new Set(emailCandidates.map((email) => email.toLowerCase()))),
        connections,
        followers,
        scrape_status: "ok",
        scrape_error: ""
      }
    }).catch(() => {});
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "startSearch") collectSearch(message.runId || "");
    if (message.type === "pauseSearch") paused = true;
    if (message.type === "resumeSearch") paused = false;
    if (message.type === "stopSearch") { stopRequested = true; paused = false; }
    if (message.type === "scrapeProfile") scrapeProfile();
  });
})();
