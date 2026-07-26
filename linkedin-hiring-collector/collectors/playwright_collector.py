"""Reliable local LinkedIn content-search collector."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from collectors.base_collector import BaseCollector
from collectors.linkedin_content import (
    FeedProgress,
    EMAIL_RE,
    END_OF_RESULTS_RE,
    LOAD_MORE_RE,
    POST_TEXT_SELECTOR,
    SCROLL_METRICS_JS,
    SCROLL_ROOT_JS,
    build_search_url,
    canonicalize_author_profile_url,
    canonicalize_direct_post_url,
    content_fingerprint,
    direct_post_url_from_values,
    extract_cards_batch,
    is_permalink_candidate,
    normalize_text,
    parse_age_days,
    parse_card_header,
    post_cards,
)
from config import (
    OUTPUT_DIR,
    PLAYWRIGHT_END_CONFIRMATIONS,
    PLAYWRIGHT_GROWTH_TIMEOUT_SEC,
    PLAYWRIGHT_MAX_CYCLES,
    PLAYWRIGHT_QUERY_RETRIES,
    PLAYWRIGHT_RESOLVE_POST_URLS,
    PLAYWRIGHT_TARGET_POSTS_24H,
    PLAYWRIGHT_TARGET_POSTS_7D,
    PLAYWRIGHT_URL_RESOLUTION_ATTEMPTS,
    SEARCH_QUERIES,
)
from processors.filter import process_post


logger = logging.getLogger("LinkedInCollector.Playwright")

try:
    from playwright.sync_api import (
        Page,
        TimeoutError as PlaywrightTimeout,
        sync_playwright,
    )
except ImportError:
    Page = Any
    PlaywrightTimeout = Exception
    sync_playwright = None


@dataclass(frozen=True)
class CollectorSettings:
    target_unique_posts: int
    max_cycles: int
    end_confirmations: int
    growth_timeout_seconds: float
    query_retries: int
    resolve_missing_urls: bool
    url_resolution_attempts: int


class PlaywrightCollector(BaseCollector):
    """
    Local collector that captures virtualized cards incrementally and scrolls
    the results container that owns the final real post card.
    """

    def __init__(
        self,
        max_scrolls: int | None = None,
        timeframe: str = "past-week",
        *,
        target_posts: int | None = None,
        end_confirmations: int = PLAYWRIGHT_END_CONFIRMATIONS,
        growth_timeout_seconds: float = PLAYWRIGHT_GROWTH_TIMEOUT_SEC,
        query_retries: int = PLAYWRIGHT_QUERY_RETRIES,
        resolve_missing_urls: bool = PLAYWRIGHT_RESOLVE_POST_URLS,
        url_resolution_attempts: int = PLAYWRIGHT_URL_RESOLUTION_ATTEMPTS,
        headless: bool = False,
        output_dir: Path | None = None,
    ):
        super().__init__(name="Playwright Local")
        self.base_dir = Path(__file__).resolve().parents[1]
        self.profile_dir = self.base_dir / "storage" / "chrome_profile"
        self.timeframe = timeframe
        self.headless = headless
        self.output_dir = Path(output_dir) if output_dir else OUTPUT_DIR
        timeframe_target = (
            PLAYWRIGHT_TARGET_POSTS_24H
            if timeframe == "past-24h"
            else PLAYWRIGHT_TARGET_POSTS_7D
        )
        self.settings = CollectorSettings(
            target_unique_posts=max(1, target_posts or timeframe_target),
            max_cycles=max(1, max_scrolls or PLAYWRIGHT_MAX_CYCLES),
            end_confirmations=max(1, end_confirmations),
            growth_timeout_seconds=max(0.5, growth_timeout_seconds),
            query_retries=max(0, query_retries),
            resolve_missing_urls=resolve_missing_urls,
            url_resolution_attempts=max(1, url_resolution_attempts),
        )
        self.last_run_report_path: Path | None = None
        self.was_interrupted = False
        self._run_timestamp = ""
        self._active_seen: dict[str, dict[str, Any]] = {}
        self._active_checkpoint_path: Path | None = None
        self._active_query = ""

        if sync_playwright is None:
            raise ImportError(
                "Playwright is required. Run: pip install playwright"
            )

    def collect(
        self,
        queries: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        selected_queries = list(queries or SEARCH_QUERIES)
        self.was_interrupted = False
        all_posts: dict[str, dict[str, Any]] = {}
        self._run_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_report: dict[str, Any] = {
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "timeframe": self.timeframe,
            "settings": asdict(self.settings),
            "queries": [],
            "status": "running",
        }

        logger.info(
            "Starting Playwright collector across %d queries "
            "(target=%d per query, max_cycles=%d, end_confirmations=%d).",
            len(selected_queries),
            self.settings.target_unique_posts,
            self.settings.max_cycles,
            self.settings.end_confirmations,
        )

        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                channel="chrome",
                headless=self.headless,
                args=["--start-maximized"],
                no_viewport=True,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                if not self._is_authenticated(page):
                    run_report["status"] = "not_authenticated"
                    logger.error(
                        "LinkedIn session is not authenticated. "
                        "Run setup_playwright.py first."
                    )
                    return []

                self._grant_clipboard_permissions(context)

                for query_index, query in enumerate(selected_queries, 1):
                    logger.info(
                        "[%d/%d] Local search: %s",
                        query_index,
                        len(selected_queries),
                        query,
                    )
                    try:
                        posts, query_report = self._collect_query_with_retries(
                            page,
                            query,
                            query_index,
                        )
                    except KeyboardInterrupt:
                        self.was_interrupted = True
                        posts = list(self._active_seen.values())
                        query_report = {
                            "query": query,
                            "status": "interrupted",
                            "stop_reason": "Stopped by user; partial checkpoint preserved",
                            "cycles": [],
                            "summary": {
                                "unique_cards": len(posts),
                                "resolved_post_urls": sum(
                                    1 for post in posts if post.get("post_url")
                                ),
                                "unresolved_post_urls": sum(
                                    1 for post in posts if not post.get("post_url")
                                ),
                            },
                        }
                        if self._active_checkpoint_path is not None:
                            self._write_checkpoint(
                                self._active_checkpoint_path,
                                self._active_query or query,
                                "interrupted",
                                self._active_seen,
                            )
                        logger.warning(
                            "Collection interrupted. Preserved %d posts for %s.",
                            len(posts),
                            query,
                        )
                    run_report["queries"].append(query_report)

                    for post in posts:
                        key = post["content_fingerprint"]
                        existing = all_posts.get(key)
                        if existing is None:
                            all_posts[key] = post
                        elif not existing.get("post_url") and post.get("post_url"):
                            all_posts[key] = post

                    if query_report.get("status") == "interrupted":
                        self.was_interrupted = True
                        run_report["status"] = "interrupted"
                        break

                    if query_index < len(selected_queries):
                        time.sleep(random.uniform(1.5, 3.0))
            finally:
                context.close()
                run_report["finished_at"] = datetime.now().isoformat(
                    timespec="seconds"
                )
                if run_report["status"] == "running":
                    run_report["status"] = "completed"
                run_report["summary"] = {
                    "queries_attempted": len(run_report["queries"]),
                    "unique_posts": len(all_posts),
                    "resolved_post_urls": sum(
                        1 for post in all_posts.values() if post.get("post_url")
                    ),
                    "unresolved_post_urls": sum(
                        1 for post in all_posts.values() if not post.get("post_url")
                    ),
                }
                self.last_run_report_path = self._write_run_report(run_report)

        logger.info(
            "Local collection complete: %d unique posts (%d with permalinks). "
            "Report: %s",
            len(all_posts),
            sum(1 for post in all_posts.values() if post.get("post_url")),
            self.last_run_report_path,
        )
        return list(all_posts.values())

    def _is_authenticated(self, page: Page) -> bool:
        logger.info("Checking LinkedIn login status...")
        page.goto(
            "https://www.linkedin.com/feed/",
            wait_until="domcontentloaded",
            timeout=45_000,
        )
        blocked_tokens = (
            "linkedin.com/login",
            "linkedin.com/signup",
            "authwall",
        )
        return not any(token in page.url for token in blocked_tokens)

    @staticmethod
    def _grant_clipboard_permissions(context) -> None:
        try:
            context.grant_permissions(
                ["clipboard-read", "clipboard-write"],
                origin="https://www.linkedin.com",
            )
        except Exception as exc:
            logger.debug("Could not grant clipboard permission: %r", exc)

    def _collect_query_with_retries(
        self,
        page: Page,
        query: str,
        query_index: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        last_error = ""
        for attempt in range(1, self.settings.query_retries + 2):
            try:
                return self._search_query_once(
                    page,
                    query,
                    query_index,
                    attempt,
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.exception(
                    "Query attempt %d/%d failed for %s",
                    attempt,
                    self.settings.query_retries + 1,
                    query,
                )
                if attempt <= self.settings.query_retries:
                    time.sleep(min(8.0, 2.0 * attempt))

        return [], {
            "query": query,
            "status": "error",
            "stop_reason": last_error,
            "attempts": self.settings.query_retries + 1,
            "cycles": [],
            "summary": {
                "unique_cards": 0,
                "resolved_post_urls": 0,
                "unresolved_post_urls": 0,
            },
        }

    def _search_query_once(
        self,
        page: Page,
        query: str,
        query_index: int,
        attempt: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        page.goto(
            build_search_url(query, self.timeframe),
            wait_until="domcontentloaded",
            timeout=45_000,
        )

        no_results = page.locator("h2:has-text('No results found')")
        if no_results.count() and no_results.first.is_visible():
            return [], {
                "query": query,
                "status": "no_results",
                "stop_reason": "LinkedIn displayed no results",
                "attempts": attempt,
                "cycles": [],
                "summary": {
                    "unique_cards": 0,
                    "resolved_post_urls": 0,
                    "unresolved_post_urls": 0,
                },
            }

        page.locator(POST_TEXT_SELECTOR).first.wait_for(
            state="attached",
            timeout=20_000,
        )

        seen: dict[str, dict[str, Any]] = {}
        query_report: dict[str, Any] = {
            "query": query,
            "attempts": attempt,
            "status": "running",
            "stop_reason": "",
            "cycles": [],
        }
        checkpoint_path = self._checkpoint_path(query_index, query)
        self._active_seen = seen
        self._active_checkpoint_path = checkpoint_path
        self._active_query = query

        initial = self._capture_cards(page, query, seen, cycle=0)
        self._write_checkpoint(checkpoint_path, query, "running", seen)
        logger.info(
            "  Initial capture: dom=%d unique=%d resolved_urls=%d",
            initial["dom_cards"],
            len(seen),
            initial["resolved_post_urls"],
        )

        progress = FeedProgress()
        status = "max_cycles_reached"
        stop_reason = (
            f"Reached safety limit of {self.settings.max_cycles} cycles"
        )

        for cycle in range(1, self.settings.max_cycles + 1):
            if len(seen) >= self.settings.target_unique_posts:
                status = "target_reached"
                stop_reason = (
                    f"Captured {len(seen)} unique cards "
                    f"(target {self.settings.target_unique_posts})"
                )
                break

            before_count = len(seen)
            tail_before = self._tail_signature(seen)
            scroll = self._advance_from_last_card(page)
            latest, wait_seconds = self._wait_for_new_posts(
                page,
                query,
                seen,
                before_count,
                cycle,
            )

            gained = len(seen) - before_count
            clicked_load_more = False
            if gained == 0 and scroll["at_bottom"]:
                clicked_load_more = self._click_load_more_if_present(page)
                if clicked_load_more:
                    latest, extra_wait = self._wait_for_new_posts(
                        page,
                        query,
                        seen,
                        before_count,
                        cycle,
                    )
                    wait_seconds += extra_wait
                    gained = len(seen) - before_count

            progress.observe(
                gained=gained,
                at_bottom=scroll["at_bottom"],
                moved_pixels=scroll["moved_pixels"],
                final_top=scroll["after_top"],
                height_before=scroll["before_height"],
                height_after=scroll["after_height"],
                tail_before=tail_before,
                tail_after=self._tail_signature(seen),
                clicked_load_more=clicked_load_more,
            )
            end_marker_visible = self._has_end_marker(page)
            cycle_record = {
                "cycle": cycle,
                "new_unique_posts": gained,
                "total_unique_posts": len(seen),
                "resolved_post_urls": latest["resolved_post_urls"],
                "dom_cards": latest["dom_cards"],
                "scroll_root": scroll["root"],
                "scroll_before": scroll["before_top"],
                "scroll_after": scroll["after_top"],
                "scroll_height_before": scroll["before_height"],
                "scroll_height_after": scroll["after_height"],
                "moved_pixels": scroll["moved_pixels"],
                "bottom_gap": scroll["bottom_gap"],
                "at_bottom": scroll["at_bottom"],
                "end_confirmation_count": progress.end_confirmation_count,
                "bottom_no_growth_count": progress.bottom_no_growth_count,
                "clicked_load_more": clicked_load_more,
                "height_stable": (
                    abs(scroll["after_height"] - scroll["before_height"]) <= 2
                ),
                "tail_stable": (
                    bool(tail_before)
                    and tail_before == self._tail_signature(seen)
                ),
                "end_marker_visible": end_marker_visible,
                "wait_seconds": round(wait_seconds, 2),
            }
            query_report["cycles"].append(cycle_record)
            logger.info("  CYCLE %s", json.dumps(cycle_record, sort_keys=True))

            if gained > 0:
                self._write_checkpoint(checkpoint_path, query, "running", seen)

            if progress.exhausted(self.settings.end_confirmations):
                status = "feed_exhausted"
                stop_reason = (
                    "Feed end confirmed by "
                    f"{self.settings.end_confirmations} consecutive stable "
                    "bottom, height, final-position, and final-card checks"
                )
                break
            stagnant_limit = max(
                10,
                self.settings.end_confirmations * 2,
            )
            if progress.stagnant(stagnant_limit):
                status = "feed_exhausted"
                stop_reason = (
                    "Feed end confirmed by fail-safe after "
                    f"{stagnant_limit} bottom checks with unchanged final "
                    "posts and no new results despite geometry jitter"
                )
                break
        else:
            cycle = self.settings.max_cycles

        if len(seen) >= self.settings.target_unique_posts:
            status = "target_reached"
            stop_reason = (
                f"Captured {len(seen)} unique cards "
                f"(target {self.settings.target_unique_posts})"
            )

        posts = list(seen.values())
        query_report["status"] = status
        query_report["stop_reason"] = stop_reason
        query_report["checkpoint_path"] = str(checkpoint_path)
        query_report["summary"] = {
            "unique_cards": len(posts),
            "resolved_post_urls": sum(
                1 for post in posts if post.get("post_url")
            ),
            "unresolved_post_urls": sum(
                1 for post in posts if not post.get("post_url")
            ),
            "cycles_completed": len(query_report["cycles"]),
        }
        self._write_checkpoint(checkpoint_path, query, status, seen)
        logger.info(
            "  Query finished: status=%s unique=%d resolved=%d reason=%s",
            status,
            len(posts),
            query_report["summary"]["resolved_post_urls"],
            stop_reason,
        )
        return posts, query_report

    def _capture_cards(
        self,
        page: Page,
        query: str,
        seen: dict[str, dict[str, Any]],
        cycle: int,
    ) -> dict[str, int]:
        try:
            raw_cards = extract_cards_batch(page)
        except Exception as exc:
            logger.debug("cycle=%d batch_capture_error=%r", cycle, exc)
            raw_cards = []

        new_count = 0
        for raw_card in raw_cards:
            text = normalize_text(raw_card.get("text", ""))
            if len(text) < 30:
                continue

            author_profile_url = canonicalize_author_profile_url(
                raw_card.get("author_profile_url")
            ) or ""
            author_name, author_role, age_text = parse_card_header(
                raw_card.get("inner_text", "")
            )
            fingerprint = content_fingerprint(
                text,
                author_profile_url,
                author_name,
            )
            existing = seen.get(fingerprint)

            values = list(raw_card.get("links", []))
            values.extend(raw_card.get("metadata", []))
            direct_url = direct_post_url_from_values(values)

            if existing is not None:
                if not existing.get("post_url") and direct_url:
                    existing["post_url"] = direct_url
                    existing["url_source"] = "dom"
                elif (
                    not existing.get("post_url")
                    and self.settings.resolve_missing_urls
                    and is_permalink_candidate(text)
                    and existing.get("url_resolution_attempts", 0)
                    < self.settings.url_resolution_attempts
                ):
                    existing["url_resolution_attempts"] = (
                        existing.get("url_resolution_attempts", 0) + 1
                    )
                    retried_url = self._resolve_permalink_from_menu(
                        page,
                        raw_card["dom_index"],
                    )
                    if retried_url:
                        existing["post_url"] = retried_url
                        existing["url_source"] = "copy_link_menu_retry"
                continue

            if (
                not direct_url
                and self.settings.resolve_missing_urls
                and is_permalink_candidate(text)
            ):
                url_resolution_attempts = 1
                direct_url = self._resolve_permalink_from_menu(
                    page,
                    raw_card["dom_index"],
                )
                url_source = "copy_link_menu" if direct_url else "unresolved"
            else:
                url_resolution_attempts = 0
                url_source = "dom" if direct_url else "unresolved"

            seen[fingerprint] = {
                "full_post": text,
                "author_name": author_name,
                "author_role": author_role,
                "author_profile_url": author_profile_url,
                "post_url": direct_url or "",
                "url_source": url_source,
                "url_resolution_attempts": url_resolution_attempts,
                "age_days": parse_age_days(age_text),
                "posted_date": "recent",
                "source": "playwright_local",
                "search_query": query,
                "content_fingerprint": fingerprint,
                "component_key": raw_card.get("component_key", ""),
                "email_candidates": sorted(
                    set(EMAIL_RE.findall(text))
                ),
                "first_seen_cycle": cycle,
            }
            new_count += 1

        return {
            "dom_cards": len(raw_cards),
            "new_unique_posts": new_count,
            "total_unique_posts": len(seen),
            "resolved_post_urls": sum(
                1 for post in seen.values() if post.get("post_url")
            ),
        }

    def _resolve_permalink_from_menu(
        self,
        page: Page,
        dom_index: int,
    ) -> str | None:
        cards = post_cards(page)
        if dom_index >= cards.count():
            return None

        card = cards.nth(dom_index)
        menu_button = card.locator(
            "button:has(svg#overflow-web-ios-small)"
        )
        if not menu_button.count():
            menu_button = card.locator(
                "button[aria-label*='control menu' i], "
                "button[aria-label*='More actions' i]"
            )
        if not menu_button.count():
            return None

        try:
            try:
                page.evaluate("navigator.clipboard.writeText('')")
            except Exception:
                pass
            menu_button.first.click(timeout=4_000)
            copy_items = page.get_by_text(
                re.compile(r"^\s*Copy link to post\s*$", re.IGNORECASE)
            )
            selected_item = None
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and selected_item is None:
                for item_index in range(copy_items.count()):
                    candidate = copy_items.nth(item_index)
                    if candidate.is_visible():
                        selected_item = candidate
                        break
                if selected_item is None:
                    time.sleep(0.1)
            if selected_item is None:
                raise PlaywrightTimeout("Copy link to post menu item was not visible")
            selected_item.click(timeout=4_000)
            time.sleep(0.1)
            clipboard_value = page.evaluate("navigator.clipboard.readText()")
            return canonicalize_direct_post_url(clipboard_value)
        except Exception as exc:
            logger.debug(
                "Could not resolve permalink for card %d: %r",
                dom_index,
                exc,
            )
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return None

    @staticmethod
    def _advance_from_last_card(page: Page) -> dict[str, Any]:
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
            "moved_pixels": max(
                0,
                after["top"] - before["before_top"],
            ),
        }

    def _wait_for_new_posts(
        self,
        page: Page,
        query: str,
        seen: dict[str, dict[str, Any]],
        before_count: int,
        cycle: int,
    ) -> tuple[dict[str, int], float]:
        timeout_seconds = self.settings.growth_timeout_seconds
        started = time.monotonic()
        deadline = started + timeout_seconds
        latest = self._capture_cards(page, query, seen, cycle)

        while time.monotonic() < deadline:
            if len(seen) > before_count:
                return latest, time.monotonic() - started
            time.sleep(0.45)
            latest = self._capture_cards(page, query, seen, cycle)

        return latest, timeout_seconds

    @staticmethod
    def _click_load_more_if_present(page: Page) -> bool:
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

    @staticmethod
    def _has_end_marker(page: Page) -> bool:
        """Observe LinkedIn's optional end message without trusting it alone."""
        try:
            markers = page.get_by_text(END_OF_RESULTS_RE)
            for index in range(min(markers.count(), 5)):
                if markers.nth(index).is_visible():
                    return True
        except Exception as exc:
            logger.debug("end_marker_error=%r", exc)
        return False

    @staticmethod
    def _tail_signature(
        seen: dict[str, dict[str, Any]],
        size: int = 3,
    ) -> tuple[str, ...]:
        return tuple(list(seen.keys())[-size:])

    def _checkpoint_path(self, query_index: int, query: str) -> Path:
        query_hash = content_fingerprint(query)[:10]
        checkpoint_dir = self.output_dir / "checkpoints"
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        return checkpoint_dir / (
            f"playwright_{self._run_timestamp}_{self.timeframe}_"
            f"q{query_index:02d}_{query_hash}.json"
        )

    @staticmethod
    def _write_checkpoint(
        path: Path,
        query: str,
        status: str,
        seen: dict[str, dict[str, Any]],
    ) -> None:
        posts = list(seen.values())
        qualified_posts = []
        rejection_reasons: dict[str, int] = {}
        for index, post in enumerate(posts, 1):
            lead, reason = process_post(post, index)
            if lead is not None:
                lead["in_cooldown"] = False
                qualified_posts.append(lead)
            else:
                rejection_key = reason or "unknown"
                rejection_reasons[rejection_key] = (
                    rejection_reasons.get(rejection_key, 0) + 1
                )

        payload = {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "query": query,
            "status": status,
            "unique_posts": len(seen),
            "resolved_post_urls": sum(
                1 for post in seen.values() if post.get("post_url")
            ),
            "filter_summary": {
                "qualified_before_database_dedup": len(qualified_posts),
                "rejection_reasons": rejection_reasons,
            },
            "posts": posts,
            "qualified_posts": qualified_posts,
        }
        PlaywrightCollector._atomic_json_write(path, payload)
        PlaywrightCollector._atomic_csv_write(
            path.with_suffix(".csv"),
            posts,
        )
        PlaywrightCollector._atomic_qualified_csv_write(
            path.with_name(path.stem + "_qualified.csv"),
            qualified_posts,
        )

    def _write_run_report(self, report: dict[str, Any]) -> Path:
        report_dir = self.output_dir / "diagnostics"
        report_dir.mkdir(parents=True, exist_ok=True)
        path = report_dir / (
            f"playwright_run_{self._run_timestamp}_{self.timeframe}.json"
        )
        self._atomic_json_write(path, report)
        return path

    @staticmethod
    def _atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        temporary_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        PlaywrightCollector._replace_with_retry(temporary_path, path)

    @staticmethod
    def _replace_with_retry(
        temporary_path: Path,
        destination: Path,
        attempts: int = 8,
    ) -> None:
        """Handle brief Windows/antivirus locks without restarting a query."""
        for attempt in range(1, attempts + 1):
            try:
                temporary_path.replace(destination)
                return
            except PermissionError:
                if attempt >= attempts:
                    raise
                time.sleep(0.1 * attempt)

    @staticmethod
    def _atomic_csv_write(path: Path, rows: list[dict[str, Any]]) -> None:
        fields = [
            "content_fingerprint",
            "full_post",
            "email_candidates",
            "author_name",
            "author_role",
            "author_profile_url",
            "age_days",
            "posted_date",
            "post_url",
            "search_query",
            "source",
            "first_seen_cycle",
        ]
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        with open(
            temporary_path,
            "w",
            newline="",
            encoding="utf-8-sig",
        ) as csv_file:
            writer = csv.DictWriter(
                csv_file,
                fieldnames=fields,
                extrasaction="ignore",
            )
            writer.writeheader()
            for row in rows:
                output_row = dict(row)
                output_row["email_candidates"] = "; ".join(
                    row.get("email_candidates", [])
                )
                writer.writerow(output_row)
        PlaywrightCollector._replace_with_retry(temporary_path, path)

    @staticmethod
    def _atomic_qualified_csv_write(
        path: Path,
        rows: list[dict[str, Any]],
    ) -> None:
        fields = [
            "post_key",
            "content_fingerprint",
            "recruiter_email",
            "all_emails",
            "recruiter_name",
            "recruiter_role",
            "job_role",
            "full_post",
            "post_url",
            "post_age_days",
            "trust_score",
            "review_needed",
            "scam_flags",
            "source",
            "collected_at",
        ]
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        with open(
            temporary_path,
            "w",
            newline="",
            encoding="utf-8-sig",
        ) as csv_file:
            writer = csv.DictWriter(
                csv_file,
                fieldnames=fields,
                extrasaction="ignore",
            )
            writer.writeheader()
            for row in rows:
                output_row = dict(row)
                output_row["all_emails"] = "; ".join(
                    row.get("all_emails", [])
                )
                output_row["scam_flags"] = "; ".join(
                    row.get("scam_flags", [])
                )
                writer.writerow(output_row)
        PlaywrightCollector._replace_with_retry(temporary_path, path)


def main() -> int:
    """Run a controlled local collection for one configured role."""
    parser = argparse.ArgumentParser(
        description="Run the production Playwright collector for one role."
    )
    parser.add_argument("--query")
    parser.add_argument("--query-index", type=int, default=1)
    parser.add_argument(
        "--timeframe",
        choices=["past-24h", "past-week"],
        default="past-week",
    )
    parser.add_argument(
        "--target",
        type=int,
        default=None,
        help=(
            "Override per-role target "
            f"(defaults: {PLAYWRIGHT_TARGET_POSTS_24H} for 24h, "
            f"{PLAYWRIGHT_TARGET_POSTS_7D} for 7d)"
        ),
    )
    parser.add_argument("--max-cycles", type=int, default=PLAYWRIGHT_MAX_CYCLES)
    parser.add_argument(
        "--end-confirmations",
        type=int,
        default=PLAYWRIGHT_END_CONFIRMATIONS,
    )
    parser.add_argument(
        "--growth-timeout",
        type=float,
        default=PLAYWRIGHT_GROWTH_TIMEOUT_SEC,
    )
    parser.add_argument("--headless", action="store_true")
    resolve_group = parser.add_mutually_exclusive_group()
    resolve_group.add_argument(
        "--resolve-urls",
        dest="resolve_urls",
        action="store_true",
    )
    resolve_group.add_argument(
        "--no-resolve-urls",
        dest="resolve_urls",
        action="store_false",
    )
    parser.set_defaults(resolve_urls=PLAYWRIGHT_RESOLVE_POST_URLS)
    parser.add_argument(
        "--url-resolution-attempts",
        type=int,
        default=PLAYWRIGHT_URL_RESOLUTION_ATTEMPTS,
    )
    args = parser.parse_args()

    if args.query:
        query = args.query
    elif 1 <= args.query_index <= len(SEARCH_QUERIES):
        query = SEARCH_QUERIES[args.query_index - 1]
    else:
        parser.error(
            f"--query-index must be between 1 and {len(SEARCH_QUERIES)}"
        )

    from config import setup_logging

    setup_logging()
    collector = PlaywrightCollector(
        max_scrolls=args.max_cycles,
        timeframe=args.timeframe,
        target_posts=args.target,
        end_confirmations=args.end_confirmations,
        growth_timeout_seconds=args.growth_timeout,
        resolve_missing_urls=args.resolve_urls,
        url_resolution_attempts=args.url_resolution_attempts,
        headless=args.headless,
    )
    posts = collector.collect([query])
    result = {
        "unique_posts": len(posts),
        "resolved_post_urls": sum(
            1 for post in posts if post.get("post_url")
        ),
        "report": str(collector.last_run_report_path or ""),
    }
    print(json.dumps(result, sort_keys=True))
    return 0 if posts else 1


if __name__ == "__main__":
    raise SystemExit(main())
