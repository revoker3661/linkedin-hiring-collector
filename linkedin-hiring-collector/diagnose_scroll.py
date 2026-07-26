"""
One-role LinkedIn content-search scrolling diagnostic.

This tool is intentionally isolated from main.py and the production collectors.
It proves whether the browser can traverse one search deeply before the main
pipeline is changed.

Acceptance rule:
  - TARGET_REACHED: capture TARGET unique post cards for one query, or
  - FEED_EXHAUSTED: reach the loaded feed end repeatedly without discovering
    another unique post card.

Uniqueness uses a canonical direct post URL when LinkedIn exposes one. When it
does not, the diagnostic uses a SHA-256 fingerprint of normalized post text.
The fallback proves scrolling depth, but it is not a substitute for a direct
post URL in the final production collector.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit


BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "storage" / "chrome_profile"
LOG_DIR = BASE_DIR / "logs"
REPORT_DIR = BASE_DIR / "output" / "diagnostics"

DEFAULT_QUERY = '"Hiring" AND "AI Engineer" AND "gmail.com"'
DEFAULT_TARGET = 200
DEFAULT_MAX_CYCLES = 250
DEFAULT_END_CONFIRMATIONS = 8
DEFAULT_GROWTH_TIMEOUT_SECONDS = 8.0

POST_CARD_SELECTOR = "div[role='listitem']"
POST_TEXT_SELECTOR = "[data-testid='expandable-text-box']"

DIRECT_ACTIVITY_RE = re.compile(
    r"/feed/update/urn:li:activity:(\d+)", re.IGNORECASE
)
DIRECT_POST_RE = re.compile(
    r"/posts/[^/?#]*-(?:activity|share|ugcpost)-(\d+)(?:-[^/?#]+)?",
    re.IGNORECASE,
)
LOAD_MORE_RE = re.compile(
    r"(show|see|load)\s+more(\s+results)?", re.IGNORECASE
)


@dataclass
class DiagnosticSettings:
    query: str
    timeframe: str
    target_unique_posts: int
    max_cycles: int
    end_confirmations: int
    growth_timeout_seconds: float
    headless: bool


def normalize_text(text: str) -> str:
    """Normalize dynamic whitespace before creating a stable content key."""
    return " ".join((text or "").split()).strip()


def text_fingerprint(text: str) -> str:
    normalized = normalize_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def canonicalize_direct_post_url(url: str | None) -> str | None:
    """Return a canonical direct LinkedIn post URL, never a profile/company URL."""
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

    path = parsed.path.rstrip("/")
    activity_match = DIRECT_ACTIVITY_RE.search(path)
    if activity_match:
        activity_id = activity_match.group(1)
        return f"https://www.linkedin.com/feed/update/urn:li:activity:{activity_id}"

    post_match = DIRECT_POST_RE.search(path)
    if post_match:
        return urlunsplit(("https", "www.linkedin.com", path, "", ""))

    return None


def build_search_url(query: str, timeframe: str) -> str:
    return (
        "https://www.linkedin.com/search/results/content/"
        f"?datePosted=%22{timeframe}%22"
        f"&keywords={quote(query)}"
        "&origin=FACETED_SEARCH"
        "&sortBy=%22date_posted%22"
    )


def setup_logger(timestamp: str) -> tuple[logging.Logger, Path]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"scroll_diagnostic_{timestamp}.log"

    logger = logging.getLogger("LinkedInScrollDiagnostic")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(formatter)

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    logger.addHandler(console)
    logger.addHandler(file_handler)
    return logger, log_path


def post_cards(page):
    """Only list items that contain LinkedIn's semantic post-text test id."""
    text_locator = page.locator(POST_TEXT_SELECTOR)
    return page.locator(POST_CARD_SELECTOR).filter(has=text_locator)


def capture_cards(
    page,
    seen_posts: dict[str, dict[str, Any]],
    cycle: int,
    logger: logging.Logger,
) -> dict[str, int]:
    """
    Capture every post currently retained in the DOM.

    This runs after every scroll so virtualized cards are saved before LinkedIn
    can remove them from the DOM.
    """
    try:
        raw_cards = page.locator(POST_CARD_SELECTOR).evaluate_all(
            """
            (elements, textSelector) => elements
                .map((element) => {
                    const textElement = element.querySelector(textSelector);
                    if (!textElement) return null;
                    return {
                        text: textElement.textContent || "",
                        links: Array.from(element.querySelectorAll("a[href]"))
                            .map((link) => link.href || link.getAttribute("href") || "")
                    };
                })
                .filter(Boolean)
            """,
            POST_TEXT_SELECTOR,
        )
    except Exception as exc:
        logger.debug("cycle=%s batch_capture_error=%r", cycle, exc)
        raw_cards = []

    dom_cards = len(raw_cards)
    newly_seen = 0
    new_direct_urls = 0

    for index, raw_card in enumerate(raw_cards):
        text = normalize_text(raw_card.get("text", ""))
        if len(text) < 30:
            continue

        direct_url = None
        for href in raw_card.get("links", []):
            direct_url = canonicalize_direct_post_url(href)
            if direct_url:
                break

        digest = text_fingerprint(text)
        unique_key = f"url:{direct_url}" if direct_url else f"text:{digest}"
        if unique_key in seen_posts:
            continue

        seen_posts[unique_key] = {
            "key": unique_key,
            "direct_post_url": direct_url,
            "text_sha256": digest,
            "text_length": len(text),
            "first_seen_cycle": cycle,
        }
        newly_seen += 1
        if direct_url:
            new_direct_urls += 1

    return {
        "dom_cards": dom_cards,
        "new_unique_posts": newly_seen,
        "new_direct_urls": new_direct_urls,
        "total_unique_posts": len(seen_posts),
        "total_direct_urls": sum(
            1 for item in seen_posts.values() if item["direct_post_url"]
        ),
    }


SCROLL_ROOT_JS = """
(element, requestedFraction) => {
    function isScrollable(node) {
        if (!node) return false;
        const style = window.getComputedStyle(node);
        const overflowY = style.overflowY || "";
        return /(auto|scroll|overlay)/.test(overflowY)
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
        const overflowY = style.overflowY || "";
        return /(auto|scroll|overlay)/.test(overflowY)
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


def advance_from_last_card(page, logger: logging.Logger) -> dict[str, Any]:
    """
    Anchor to the last actual post card, then scroll its nearest scrollable
    ancestor. This avoids dependence on the mouse pointer's location.
    """
    cards = post_cards(page)
    count = cards.count()
    if count == 0:
        return {
            "root": "none",
            "before_top": 0,
            "before_height": 0,
            "client_height": 0,
            "requested_pixels": 0,
            "after_top": 0,
            "after_height": 0,
            "bottom_gap": 0,
            "at_bottom": True,
            "moved_pixels": 0,
        }

    last_card = cards.nth(count - 1)
    try:
        last_card.scroll_into_view_if_needed(timeout=10_000)
    except Exception as exc:
        logger.debug("scroll_into_view_if_needed error: %r", exc)

    before = last_card.evaluate(SCROLL_ROOT_JS, 0.78)
    time.sleep(0.35)
    after = last_card.evaluate(SCROLL_METRICS_JS)
    return {
        **before,
        "after_top": after["top"],
        "after_height": after["height"],
        "bottom_gap": after["bottom_gap"],
        "at_bottom": after["at_bottom"],
        "moved_pixels": max(0, after["top"] - before["before_top"]),
    }


def click_load_more_if_present(page, logger: logging.Logger) -> bool:
    try:
        buttons = page.get_by_role("button", name=LOAD_MORE_RE)
        for index in range(min(buttons.count(), 5)):
            button = buttons.nth(index)
            if button.is_visible():
                button.click(timeout=5_000)
                logger.info("Clicked an explicit load-more-results control.")
                return True
    except Exception as exc:
        logger.debug("load_more_error=%r", exc)
    return False


def wait_for_new_posts(
    page,
    seen_posts: dict[str, dict[str, Any]],
    before_count: int,
    cycle: int,
    timeout_seconds: float,
    logger: logging.Logger,
) -> tuple[dict[str, int], float]:
    deadline = time.monotonic() + timeout_seconds
    latest = capture_cards(page, seen_posts, cycle, logger)

    while time.monotonic() < deadline:
        if latest["total_unique_posts"] > before_count:
            return latest, max(0.0, timeout_seconds - (deadline - time.monotonic()))
        time.sleep(0.45)
        latest = capture_cards(page, seen_posts, cycle, logger)

    return latest, timeout_seconds


def run_diagnostic(settings: DiagnosticSettings) -> tuple[int, Path | None]:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    logger, log_path = setup_logger(timestamp)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"scroll_diagnostic_{timestamp}.json"

    logger.info("Starting isolated one-role scrolling diagnostic.")
    logger.info("Acceptance target: %s unique post cards.", settings.target_unique_posts)
    logger.info("Query: %s", settings.query)
    logger.info("Production pipeline will not be invoked or modified by this run.")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.error(
            "Playwright is not installed. Install it and Chromium before running "
            "this diagnostic."
        )
        return 2, None

    report: dict[str, Any] = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "settings": asdict(settings),
        "log_path": str(log_path),
        "status": "running",
        "stop_reason": None,
        "cycles": [],
        "unique_posts": [],
    }
    seen_posts: dict[str, dict[str, Any]] = {}
    status = "error"
    stop_reason = "unexpected error"

    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                channel="chrome",
                headless=settings.headless,
                args=["--start-maximized"],
                no_viewport=True,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(
                    "https://www.linkedin.com/feed/",
                    wait_until="domcontentloaded",
                    timeout=45_000,
                )

                if any(
                    token in page.url
                    for token in ("linkedin.com/login", "linkedin.com/signup", "authwall")
                ):
                    status = "not_authenticated"
                    stop_reason = "LinkedIn session is not authenticated"
                    logger.error(stop_reason)
                else:
                    search_url = build_search_url(settings.query, settings.timeframe)
                    page.goto(
                        search_url,
                        wait_until="domcontentloaded",
                        timeout=45_000,
                    )
                    page.locator(POST_TEXT_SELECTOR).first.wait_for(
                        state="attached",
                        timeout=20_000,
                    )

                    initial = capture_cards(page, seen_posts, 0, logger)
                    logger.info("Initial capture: %s", json.dumps(initial, sort_keys=True))

                    end_confirmation_count = 0
                    no_movement_count = 0

                    for cycle in range(1, settings.max_cycles + 1):
                        if len(seen_posts) >= settings.target_unique_posts:
                            status = "target_reached"
                            stop_reason = (
                                f"Captured {len(seen_posts)} unique post cards "
                                f"(target {settings.target_unique_posts})"
                            )
                            break

                        before_count = len(seen_posts)
                        scroll = advance_from_last_card(page, logger)
                        latest, wait_seconds = wait_for_new_posts(
                            page=page,
                            seen_posts=seen_posts,
                            before_count=before_count,
                            cycle=cycle,
                            timeout_seconds=settings.growth_timeout_seconds,
                            logger=logger,
                        )

                        gained = len(seen_posts) - before_count
                        clicked_load_more = False
                        if gained == 0 and scroll["at_bottom"]:
                            clicked_load_more = click_load_more_if_present(page, logger)
                            if clicked_load_more:
                                latest, extra_wait = wait_for_new_posts(
                                    page=page,
                                    seen_posts=seen_posts,
                                    before_count=before_count,
                                    cycle=cycle,
                                    timeout_seconds=settings.growth_timeout_seconds,
                                    logger=logger,
                                )
                                wait_seconds += extra_wait
                                gained = len(seen_posts) - before_count

                        if gained > 0:
                            end_confirmation_count = 0
                            no_movement_count = 0
                        else:
                            if scroll["at_bottom"]:
                                end_confirmation_count += 1
                            if scroll["moved_pixels"] <= 2:
                                no_movement_count += 1
                            else:
                                no_movement_count = 0

                        cycle_record = {
                            "cycle": cycle,
                            "new_unique_posts": gained,
                            "total_unique_posts": len(seen_posts),
                            "total_direct_urls": latest["total_direct_urls"],
                            "dom_cards": latest["dom_cards"],
                            "scroll_root": scroll["root"],
                            "scroll_before": scroll["before_top"],
                            "scroll_after": scroll["after_top"],
                            "scroll_height_before": scroll["before_height"],
                            "scroll_height_after": scroll["after_height"],
                            "moved_pixels": scroll["moved_pixels"],
                            "bottom_gap": scroll["bottom_gap"],
                            "at_bottom": scroll["at_bottom"],
                            "end_confirmation_count": end_confirmation_count,
                            "clicked_load_more": clicked_load_more,
                            "wait_seconds": round(wait_seconds, 2),
                        }
                        report["cycles"].append(cycle_record)
                        logger.info("CYCLE %s", json.dumps(cycle_record, sort_keys=True))

                        if (
                            end_confirmation_count >= settings.end_confirmations
                            and no_movement_count >= settings.end_confirmations
                        ):
                            status = "feed_exhausted"
                            stop_reason = (
                                "Reached the same feed end "
                                f"{settings.end_confirmations} times without a new post"
                            )
                            break
                    else:
                        status = "max_cycles_reached"
                        stop_reason = (
                            f"Reached safety limit of {settings.max_cycles} cycles "
                            f"with {len(seen_posts)} unique posts"
                        )

                    if len(seen_posts) >= settings.target_unique_posts:
                        status = "target_reached"
                        stop_reason = (
                            f"Captured {len(seen_posts)} unique post cards "
                            f"(target {settings.target_unique_posts})"
                        )
            finally:
                context.close()
    except Exception as exc:
        logger.exception("Diagnostic failed: %s", exc)
        status = "error"
        stop_reason = f"{type(exc).__name__}: {exc}"

    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    report["status"] = status
    report["stop_reason"] = stop_reason
    report["summary"] = {
        "unique_post_cards": len(seen_posts),
        "direct_post_urls": sum(
            1 for item in seen_posts.values() if item["direct_post_url"]
        ),
        "cycles_completed": len(report["cycles"]),
        "target": settings.target_unique_posts,
    }
    report["unique_posts"] = list(seen_posts.values())

    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Diagnostic status: %s", status)
    logger.info("Stop reason: %s", stop_reason)
    logger.info("Report: %s", report_path)
    logger.info("Log: %s", log_path)

    return (0 if status in {"target_reached", "feed_exhausted"} else 1), report_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prove deep scrolling for one LinkedIn content-search query."
    )
    parser.add_argument("--query", default=DEFAULT_QUERY)
    parser.add_argument(
        "--timeframe",
        choices=["past-24h", "past-week"],
        default="past-week",
    )
    parser.add_argument("--target", type=int, default=DEFAULT_TARGET)
    parser.add_argument("--max-cycles", type=int, default=DEFAULT_MAX_CYCLES)
    parser.add_argument(
        "--end-confirmations",
        type=int,
        default=DEFAULT_END_CONFIRMATIONS,
    )
    parser.add_argument(
        "--growth-timeout",
        type=float,
        default=DEFAULT_GROWTH_TIMEOUT_SECONDS,
    )
    parser.add_argument("--headless", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.target <= 0:
        raise SystemExit("--target must be positive")
    if args.max_cycles <= 0:
        raise SystemExit("--max-cycles must be positive")
    if args.end_confirmations <= 0:
        raise SystemExit("--end-confirmations must be positive")
    if args.growth_timeout <= 0:
        raise SystemExit("--growth-timeout must be positive")

    settings = DiagnosticSettings(
        query=args.query,
        timeframe=args.timeframe,
        target_unique_posts=args.target,
        max_cycles=args.max_cycles,
        end_confirmations=args.end_confirmations,
        growth_timeout_seconds=args.growth_timeout,
        headless=args.headless,
    )
    exit_code, _ = run_diagnostic(settings)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
