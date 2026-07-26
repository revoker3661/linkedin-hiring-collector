"""Stable primitives for LinkedIn content-search collection."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit


POST_CARD_SELECTOR = "div[role='listitem']"
POST_TEXT_SELECTOR = "[data-testid='expandable-text-box']"

DIRECT_ACTIVITY_RE = re.compile(
    r"/feed/update/urn:li:activity:(\d+)", re.IGNORECASE
)
DIRECT_POST_RE = re.compile(
    r"/posts/[^/?#]*-(?:activity|share|ugcpost)-(\d+)(?:-[^/?#]+)?",
    re.IGNORECASE,
)
ACTIVITY_URN_RE = re.compile(
    r"urn(?::|%3A)li(?::|%3A)activity(?::|%3A)(\d+)", re.IGNORECASE
)
POST_AGE_RE = re.compile(r"\b(\d+)\s*(m|h|d|w)\b", re.IGNORECASE)
EMAIL_RE = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
    re.IGNORECASE,
)
LOAD_MORE_RE = re.compile(
    r"(show|see|load)\s+more(\s+results)?", re.IGNORECASE
)
END_OF_RESULTS_RE = re.compile(
    r"(you(?:'|’)ve\s+(?:viewed|reached)\s+(?:all|the end)"
    r"|no\s+more\s+results|that(?:'|’)s\s+all)",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    return " ".join((text or "").split()).strip()


def content_fingerprint(
    text: str,
    author_profile_url: str = "",
    author_name: str = "",
) -> str:
    """Identify a post without relying on dynamic age/reaction counters."""
    stable_author = (
        canonicalize_author_profile_url(author_profile_url)
        or normalize_text(author_name).casefold()
    )
    material = f"{stable_author}\n{normalize_text(text)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def activity_id_from_url(url: str | None) -> str:
    """Extract LinkedIn's stable numeric post/activity identity when present."""
    canonical = canonicalize_direct_post_url(url)
    if not canonical:
        return ""
    activity_match = DIRECT_ACTIVITY_RE.search(canonical)
    if activity_match:
        return activity_match.group(1)
    post_match = DIRECT_POST_RE.search(canonical)
    return post_match.group(1) if post_match else ""


def canonicalize_author_profile_url(url: str | None) -> str | None:
    if not url:
        return None
    candidate = url.strip()
    if candidate.startswith("/"):
        candidate = f"https://www.linkedin.com{candidate}"
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    host = parsed.netloc.lower().split(":")[0]
    if host not in {"linkedin.com", "www.linkedin.com"}:
        return None
    if not parsed.path.lower().startswith("/in/"):
        return None
    return urlunsplit(("https", "www.linkedin.com", parsed.path.rstrip("/"), "", ""))


def canonicalize_direct_post_url(url: str | None) -> str | None:
    """Return a canonical post permalink and reject profiles/company pages."""
    if not url:
        return None

    candidate = url.strip().replace("&amp;", "&")
    if candidate.startswith("/"):
        candidate = f"https://www.linkedin.com{candidate}"

    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None

    host = parsed.netloc.lower().split(":")[0]
    if host not in {"linkedin.com", "www.linkedin.com"}:
        return None

    path = parsed.path.rstrip("/")
    activity_match = DIRECT_ACTIVITY_RE.search(path)
    if activity_match:
        return (
            "https://www.linkedin.com/feed/update/urn:li:activity:"
            f"{activity_match.group(1)}"
        )

    post_match = DIRECT_POST_RE.search(path)
    if post_match:
        return urlunsplit(("https", "www.linkedin.com", path, "", ""))

    return None


def direct_post_url_from_values(values: list[str] | tuple[str, ...]) -> str | None:
    """Find a permalink in hrefs or DOM metadata containing an activity URN."""
    for value in values:
        direct_url = canonicalize_direct_post_url(value)
        if direct_url:
            return direct_url

        urn_match = ACTIVITY_URN_RE.search(value or "")
        if urn_match:
            return (
                "https://www.linkedin.com/feed/update/urn:li:activity:"
                f"{urn_match.group(1)}"
            )
    return None


def build_search_url(query: str, timeframe: str) -> str:
    return (
        "https://www.linkedin.com/search/results/content/"
        f"?datePosted=%22{timeframe}%22"
        f"&keywords={quote(query)}"
        "&origin=FACETED_SEARCH"
        "&sortBy=%22date_posted%22"
    )


def parse_age_days(age_text: str) -> int:
    match = POST_AGE_RE.search(age_text or "")
    if not match:
        return -1
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if unit in {"m", "h"}:
        return 0
    if unit == "d":
        return amount
    return amount * 7


def parse_card_header(inner_text: str) -> tuple[str, str, str]:
    """Extract author, headline and age from current LinkedIn search-card text."""
    lines = [line.strip() for line in (inner_text or "").splitlines() if line.strip()]
    author_name = "Unknown"
    author_role = ""

    if "Feed post" in lines:
        marker = lines.index("Feed post")
        if marker + 1 < len(lines):
            author_name = lines[marker + 1]
        role_index = marker + 2
        if role_index < len(lines) and lines[role_index].startswith("•"):
            role_index += 1
        if role_index < len(lines):
            author_role = lines[role_index]

    age_text = next(
        (line for line in lines if POST_AGE_RE.search(line)),
        "",
    )
    return author_name, author_role, age_text


def is_permalink_candidate(text: str) -> bool:
    """Limit menu interactions to records that can plausibly become leads."""
    return len(normalize_text(text)) >= 80 and bool(EMAIL_RE.search(text or ""))


@dataclass
class FeedProgress:
    end_confirmation_count: int = 0
    bottom_no_growth_count: int = 0
    last_final_top: float | None = None
    last_height: float | None = None
    last_tail: tuple[str, ...] = ()

    def observe(
        self,
        *,
        gained: int,
        at_bottom: bool,
        moved_pixels: float,
        final_top: float,
        height_before: float,
        height_after: float,
        tail_before: tuple[str, ...],
        tail_after: tuple[str, ...],
        clicked_load_more: bool = False,
    ) -> None:
        """
        Count consecutive stable final feed states.

        `scroll_into_view_if_needed()` can move the container upward before
        every probe, after which our scroll moves it back to the same bottom.
        That harmless within-cycle bounce must not reset exhaustion. Compare
        the final resting position across probes instead.
        """
        height_stable = abs(height_after - height_before) <= 2
        tail_stable = bool(tail_before) and tail_before == tail_after
        bottom_without_growth = (
            gained == 0
            and at_bottom
            and tail_stable
            and not clicked_load_more
        )
        if bottom_without_growth:
            self.bottom_no_growth_count += 1
        else:
            self.bottom_no_growth_count = 0

        content_stable = (
            bottom_without_growth
            and height_stable
        )
        same_final_state = (
            self.last_final_top is not None
            and self.last_height is not None
            and abs(final_top - self.last_final_top) <= 2
            and abs(height_after - self.last_height) <= 2
            and tail_after == self.last_tail
        )

        if not content_stable:
            self.end_confirmation_count = 0
        elif same_final_state:
            self.end_confirmation_count += 1
        else:
            # This is the first stable observation at a new final state.
            self.end_confirmation_count = 1

        self.last_final_top = final_top
        self.last_height = height_after
        self.last_tail = tail_after

    def exhausted(self, required_confirmations: int) -> bool:
        return self.end_confirmation_count >= required_confirmations

    def stagnant(self, maximum_bottom_checks: int) -> bool:
        """Fail-safe for harmless geometry jitter at an otherwise fixed end."""
        return self.bottom_no_growth_count >= maximum_bottom_checks


def post_cards(page):
    text_locator = page.locator(POST_TEXT_SELECTOR)
    return page.locator(POST_CARD_SELECTOR).filter(has=text_locator)


def extract_cards_batch(page) -> list[dict[str, Any]]:
    """Extract all retained cards in one browser round trip."""
    return page.locator(POST_CARD_SELECTOR).evaluate_all(
        """
        (elements, textSelector) => elements
            .map((element) => {
                const textElement = element.querySelector(textSelector);
                if (!textElement) return null;

                const links = Array.from(element.querySelectorAll("a[href]"))
                    .map((link) => link.href || link.getAttribute("href") || "");
                const authorProfile = links.find((href) => {
                    try {
                        return new URL(href, location.origin).pathname.startsWith("/in/");
                    } catch {
                        return false;
                    }
                }) || "";

                const metadata = [];
                for (const node of [element, ...element.querySelectorAll("*")]) {
                    for (const attribute of node.attributes || []) {
                        const value = attribute.value || "";
                        if (
                            /urn(?::|%3A)li(?::|%3A)activity/i.test(value)
                            || /\\/feed\\/update\\/urn:li:activity:/i.test(value)
                            || /\\/posts\\/[^/?#]*-(activity|share|ugcpost)-\\d+/i.test(value)
                        ) {
                            metadata.push(value);
                        }
                    }
                }

                return {
                    text: textElement.textContent || "",
                    inner_text: element.innerText || "",
                    links,
                    author_profile_url: authorProfile,
                    component_key: element.getAttribute("componentkey") || "",
                    metadata
                };
            })
            .filter(Boolean)
            .map((card, cardIndex) => ({ ...card, dom_index: cardIndex }))
        """,
        POST_TEXT_SELECTOR,
    )


SCROLL_ROOT_JS = """
(element, requestedFraction) => {
    function isScrollable(node) {
        if (!node) return false;
        const style = window.getComputedStyle(node);
        return /(auto|scroll|overlay)/.test(style.overflowY || "")
            && node.scrollHeight > node.clientHeight + 40;
    }

    let root = element.parentElement;
    while (root && root !== document.body && !isScrollable(root)) {
        root = root.parentElement;
    }

    let kind = "element";
    if (!root || root === document.body) {
        root = document.scrollingElement || document.documentElement;
        kind = "document";
    }

    const beforeTop = root.scrollTop;
    const beforeHeight = root.scrollHeight;
    const clientHeight = root.clientHeight || window.innerHeight;
    const requestedPixels = Math.max(
        360,
        Math.min(1000, Math.round(clientHeight * requestedFraction))
    );
    root.scrollBy({ top: requestedPixels, left: 0, behavior: "smooth" });

    const labelParts = [
        kind,
        root.tagName ? root.tagName.toLowerCase() : "unknown",
        root.getAttribute ? root.getAttribute("role") || "" : "",
        root.getAttribute ? root.getAttribute("data-testid") || "" : "",
        root.id || "",
    ].filter(Boolean);

    return {
        root: labelParts.join(":"),
        before_top: beforeTop,
        before_height: beforeHeight,
        client_height: clientHeight,
        requested_pixels: requestedPixels,
    };
}
"""


SCROLL_METRICS_JS = """
(element) => {
    function isScrollable(node) {
        if (!node) return false;
        const style = window.getComputedStyle(node);
        return /(auto|scroll|overlay)/.test(style.overflowY || "")
            && node.scrollHeight > node.clientHeight + 40;
    }

    let root = element.parentElement;
    while (root && root !== document.body && !isScrollable(root)) {
        root = root.parentElement;
    }

    let kind = "element";
    if (!root || root === document.body) {
        root = document.scrollingElement || document.documentElement;
        kind = "document";
    }

    const top = root.scrollTop;
    const height = root.scrollHeight;
    const clientHeight = root.clientHeight || window.innerHeight;
    const bottomGap = Math.max(0, height - clientHeight - top);
    const labelParts = [
        kind,
        root.tagName ? root.tagName.toLowerCase() : "unknown",
        root.getAttribute ? root.getAttribute("role") || "" : "",
        root.getAttribute ? root.getAttribute("data-testid") || "" : "",
        root.id || "",
    ].filter(Boolean);

    return {
        root: labelParts.join(":"),
        top,
        height,
        client_height: clientHeight,
        bottom_gap: bottomGap,
        at_bottom: bottomGap <= 80,
    };
}
"""
