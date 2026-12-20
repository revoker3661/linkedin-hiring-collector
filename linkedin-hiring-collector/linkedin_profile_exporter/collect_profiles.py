"""Collect visible LinkedIn People search profiles into an Excel workbook.

This module deliberately lives beside, rather than inside, the hiring-post
pipeline. It reuses the same persistent Chrome profile, scroll-root detection,
five-check feed exhaustion, atomic checkpoints, and run-folder convention.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import random
import re
import subprocess
import sys
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collectors.linkedin_content import (
    FeedProgress,
    LOAD_MORE_RE,
    SCROLL_METRICS_JS,
    SCROLL_ROOT_JS,
    canonicalize_author_profile_url,
    normalize_text,
)

try:
    from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, sync_playwright
except ImportError:  # pragma: no cover - setup error handled by main()
    Page = Any
    PlaywrightTimeout = Exception
    sync_playwright = None


LOGGER = logging.getLogger("LinkedInProfileExporter")
PROFILE_DIR = REPO_ROOT / "storage" / "chrome_profile"
DEFAULT_QUERY_FILE = Path(__file__).with_name("profile_queries.txt")
PROFILE_CARD_SELECTOR = "div[role='listitem']"
PROFILE_HREF_RE = re.compile(r"/in/[^/?#]+", re.IGNORECASE)
EMAIL_RE = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
    re.IGNORECASE,
)
NAVIGATION_NOISE = {
    "message",
    "connect",
    "follow",
    "more",
    "contact info",
    "show all experiences",
    "show all education",
    "see more",
}


def load_queries(path: Path = DEFAULT_QUERY_FILE) -> list[str]:
    queries: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            queries.append(line)
    return queries


def build_people_search_url(query: str) -> str:
    return (
        "https://www.linkedin.com/search/results/people/"
        f"?keywords={quote(query)}&origin=GLOBAL_SEARCH_HEADER"
    )


def canonical_profile_url(url: str | None) -> str:
    canonical = canonicalize_author_profile_url(url)
    return canonical or ""


def profile_key(profile_url: str, name: str = "") -> str:
    material = canonical_profile_url(profile_url) or normalize_text(name).casefold()
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    for attempt in range(1, 9):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(0.1 * attempt)


def _atomic_json(path: Path, payload: Any) -> None:
    _atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False))


def _atomic_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "profile_url", "name", "headline", "location", "intro_text",
        "about", "experience", "education", "skills", "contact_info",
        "email_candidates", "connections", "followers", "search_query",
        "collected_at", "scrape_status", "scrape_error", "profile_text",
        "profile_sections_json", "search_card_text",
    ]
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for source in rows:
            row = dict(source)
            for field in ("email_candidates",):
                if isinstance(row.get(field), list):
                    row[field] = "; ".join(row[field])
            writer.writerow(row)
    for attempt in range(1, 9):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(0.1 * attempt)


def _extract_profile_cards(page: Page) -> list[dict[str, str]]:
    return page.locator(PROFILE_CARD_SELECTOR).evaluate_all(
        """
        (elements) => elements.map((element) => {
            const links = Array.from(element.querySelectorAll('a[href]'));
            const profile = links.find((link) => {
                const href = link.href || link.getAttribute('href') || '';
                return /linkedin\\.com\\/in\\//i.test(href);
            });
            if (!profile) return null;
            const href = profile.href || profile.getAttribute('href') || '';
            const text = (element.innerText || '').trim();
            const profileText = (profile.innerText || profile.getAttribute('aria-label') || '').trim();
            const lines = text.split(/\\n+/).map((line) => line.trim()).filter(Boolean);
            return {
                profile_url: href,
                profile_label: profileText,
                card_text: text,
                first_line: lines[0] || profileText || '',
            };
        }).filter(Boolean)
        """
    )


def _normalize_card(raw: dict[str, str], query: str) -> dict[str, str] | None:
    url = canonical_profile_url(raw.get("profile_url"))
    if not url:
        return None
    label = normalize_text(raw.get("profile_label", ""))
    card_text = normalize_text(raw.get("card_text", ""))
    name = label or normalize_text(raw.get("first_line", ""))
    return {
        "profile_url": url,
        "name": name,
        "search_query": query,
        "search_card_text": card_text,
    }


class ProfileCollector:
    def __init__(
        self,
        *,
        output_dir: Path,
        max_cycles: int = 250,
        end_confirmations: int = 5,
        growth_timeout: float = 4.0,
        max_profiles: int | None = None,
        headless: bool = False,
    ):
        if sync_playwright is None:
            raise ImportError("Playwright is required. Run the repository setup first.")
        self.output_dir = Path(output_dir)
        self.max_cycles = max(1, max_cycles)
        self.end_confirmations = max(1, end_confirmations)
        self.growth_timeout = max(0.5, growth_timeout)
        self.max_profiles = max_profiles if max_profiles and max_profiles > 0 else None
        self.headless = headless
        self.was_interrupted = False
        self._seen: OrderedDict[str, dict[str, str]] = OrderedDict()
        self._active_query = ""
        self._active_checkpoint = self.output_dir / "checkpoints" / "profiles_checkpoint.json"

    @staticmethod
    def _is_authenticated(page: Page) -> bool:
        page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=45_000)
        return not any(token in page.url for token in ("/login", "/signup", "authwall"))

    @staticmethod
    def _click_load_more(page: Page) -> bool:
        try:
            buttons = page.get_by_role("button", name=LOAD_MORE_RE)
            for index in range(min(buttons.count(), 5)):
                button = buttons.nth(index)
                if button.is_visible():
                    button.click(timeout=5_000)
                    return True
        except Exception as exc:
            LOGGER.debug("load_more_error=%r", exc)
        return False

    @staticmethod
    def _tail_signature(seen: OrderedDict[str, dict[str, str]], size: int = 3) -> tuple[str, ...]:
        return tuple(list(seen.keys())[-size:])

    def _capture_search_cards(self, page: Page, query: str) -> int:
        added = 0
        for raw in _extract_profile_cards(page):
            profile = _normalize_card(raw, query)
            if profile is None:
                continue
            key = profile_key(profile["profile_url"], profile["name"])
            existing = self._seen.get(key)
            if existing is None:
                profile["profile_key"] = key
                self._seen[key] = profile
                added += 1
            elif not existing.get("search_card_text") and profile.get("search_card_text"):
                existing["search_card_text"] = profile["search_card_text"]
        return added

    def _advance(self, page: Page) -> dict[str, Any]:
        cards = page.locator(PROFILE_CARD_SELECTOR).filter(
            has=page.locator("a[href*='/in/']")
        )
        count = cards.count()
        if count == 0:
            return {
                "root": "none", "before_top": 0, "after_top": 0,
                "before_height": 0, "after_height": 0, "bottom_gap": 0,
                "at_bottom": True, "moved_pixels": 0,
            }
        last_card = cards.nth(count - 1)
        try:
            last_card.scroll_into_view_if_needed(timeout=10_000)
        except Exception as exc:
            LOGGER.debug("profile_scroll_into_view_error=%r", exc)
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

    def _collect_query(self, page: Page, query: str, query_index: int) -> dict[str, Any]:
        self._active_query = query
        page.goto(build_people_search_url(query), wait_until="domcontentloaded", timeout=45_000)
        try:
            page.locator("a[href*='/in/']").first.wait_for(state="attached", timeout=20_000)
        except PlaywrightTimeout:
            return {"query": query, "status": "no_results", "cycles": [], "summary": {"profiles": 0}}

        before_query = len(self._seen)
        self._capture_search_cards(page, query)
        progress = FeedProgress()
        cycles: list[dict[str, Any]] = []
        status = "max_cycles_reached"
        stop_reason = f"Reached safety limit of {self.max_cycles} cycles"

        for cycle in range(1, self.max_cycles + 1):
            if self.max_profiles and len(self._seen) >= self.max_profiles:
                status = "target_reached"
                stop_reason = f"Reached max_profiles={self.max_profiles}"
                break
            before_count = len(self._seen)
            tail_before = self._tail_signature(self._seen)
            scroll = self._advance(page)
            deadline = time.monotonic() + self.growth_timeout
            while time.monotonic() < deadline:
                gained = self._capture_search_cards(page, query)
                if gained:
                    break
                time.sleep(0.45)
            gained = len(self._seen) - before_count
            clicked = False
            if gained == 0 and scroll["at_bottom"]:
                clicked = self._click_load_more(page)
                if clicked:
                    time.sleep(0.8)
                    self._capture_search_cards(page, query)
                    gained = len(self._seen) - before_count
            tail_after = self._tail_signature(self._seen)
            progress.observe(
                gained=gained,
                at_bottom=scroll["at_bottom"],
                moved_pixels=scroll["moved_pixels"],
                final_top=scroll["after_top"],
                height_before=scroll["before_height"],
                height_after=scroll["after_height"],
                tail_before=tail_before,
                tail_after=tail_after,
                clicked_load_more=clicked,
            )
            record = {
                "cycle": cycle,
                "new_profiles": gained,
                "total_profiles": len(self._seen),
                "scroll_root": scroll["root"],
                "at_bottom": scroll["at_bottom"],
                "bottom_no_growth_count": progress.bottom_no_growth_count,
                "end_confirmation_count": progress.end_confirmation_count,
                "height_stable": abs(scroll["after_height"] - scroll["before_height"]) <= 2,
                "tail_stable": bool(tail_before) and tail_before == tail_after,
                "clicked_load_more": clicked,
            }
            cycles.append(record)
            LOGGER.info("[%d] profile query cycle %s", query_index, json.dumps(record, sort_keys=True))
            self._write_checkpoint(status="running")
            if progress.exhausted(self.end_confirmations):
                status = "feed_exhausted"
                stop_reason = f"Feed end confirmed by {self.end_confirmations} stable checks"
                break
            if progress.stagnant(max(10, self.end_confirmations * 2)):
                status = "feed_exhausted"
                stop_reason = "Feed end confirmed by bounded no-growth fail-safe"
                break

        return {
            "query": query,
            "status": status,
            "stop_reason": stop_reason,
            "cycles": cycles,
            "summary": {
                "profiles_before_query": before_query,
                "profiles_after_query": len(self._seen),
                "new_profiles": len(self._seen) - before_query,
                "cycles_completed": len(cycles),
            },
        }

    def collect(self, queries: list[str]) -> tuple[list[dict[str, str]], list[dict[str, Any]], str]:
        reports: list[dict[str, Any]] = []
        status = "completed"
        started = datetime.now().isoformat(timespec="seconds")
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                channel="chrome",
                headless=self.headless,
                args=["--start-maximized"],
                no_viewport=True,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                if not self._is_authenticated(page):
                    return [], [], "not_authenticated"
                for index, query in enumerate(queries, 1):
                    try:
                        reports.append(self._collect_query(page, query, index))
                    except KeyboardInterrupt:
                        self.was_interrupted = True
                        status = "interrupted"
                        reports.append({
                            "query": query,
                            "status": "interrupted",
                            "stop_reason": "Stopped by user; partial profile checkpoint preserved",
                            "summary": {"profiles_after_query": len(self._seen)},
                        })
                        self._write_checkpoint(status="interrupted")
                        break
                    self._write_checkpoint(status="running")
            finally:
                context.close()
        if status == "completed":
            self._write_checkpoint(status="completed")
        return list(self._seen.values()), reports, status

    def _write_checkpoint(self, *, status: str) -> None:
        _atomic_json(
            self._active_checkpoint,
            {
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "status": status,
                "active_query": self._active_query,
                "profiles": list(self._seen.values()),
            },
        )


def _profile_text_fields(data: dict[str, Any]) -> dict[str, str]:
    sections = data.get("sections") or []
    by_heading: dict[str, list[str]] = {}
    for item in sections:
        heading = normalize_text(item.get("heading", "")).casefold()
        if heading:
            by_heading.setdefault(heading, []).append(normalize_text(item.get("text", "")))
    def section_text(prefixes: tuple[str, ...]) -> str:
        values = [value for key, entries in by_heading.items() if any(key.startswith(prefix) for prefix in prefixes) for value in entries]
        return "\n\n".join(value for value in values if value)

    lines = [normalize_text(line) for line in (data.get("intro_text", "") or "").splitlines() if normalize_text(line)]
    name = normalize_text(data.get("name", ""))
    headline = next((line for line in lines if line.casefold() != name.casefold() and line.casefold() not in NAVIGATION_NOISE), "")
    location = next((line for line in lines if any(token in line.casefold() for token in ("india", "delhi", "mumbai", "bengaluru", "bangalore", "hyderabad", "pune", "chennai", "noida"))), "")
    profile_text = normalize_text(data.get("profile_text", ""))
    emails = sorted(set(EMAIL_RE.findall(profile_text)))
    return {
        "name": name,
        "headline": headline,
        "location": location,
        "about": section_text(("about",)),
        "experience": section_text(("experience",)),
        "education": section_text(("education",)),
        "skills": section_text(("skills",)),
        "email_candidates": emails,
        "profile_sections_json": json.dumps(sections, ensure_ascii=False),
    }


def _scrape_profile(page: Page, seed: dict[str, str]) -> dict[str, Any]:
    profile = dict(seed)
    profile["collected_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        page.goto(seed["profile_url"], wait_until="domcontentloaded", timeout=45_000)
        page.locator("main").first.wait_for(state="attached", timeout=20_000)
        extracted = page.locator("main").first.evaluate(
            """
            (main) => {
                const sections = Array.from(main.querySelectorAll('section')).map((section) => {
                    const heading = section.querySelector('h2, h3')?.innerText || '';
                    return { heading: heading.trim(), text: (section.innerText || '').trim() };
                }).filter((item) => item.text);
                const h1 = main.querySelector('h1');
                return {
                    name: (h1?.innerText || '').trim(),
                    intro_text: (h1?.parentElement?.parentElement?.innerText || '').trim(),
                    profile_text: (main.innerText || '').trim(),
                    sections,
                };
            }
            """
        )
        try:
            contact = page.get_by_text(re.compile(r"^Contact info$", re.IGNORECASE)).first
            if contact.count() and contact.is_visible():
                contact.click(timeout=5_000)
                modal = page.locator("[role='dialog']").first
                modal.wait_for(state="visible", timeout=5_000)
                extracted["contact_info"] = modal.inner_text()
                page.keyboard.press("Escape")
            else:
                extracted["contact_info"] = ""
        except Exception:
            extracted["contact_info"] = ""
        profile.update(_profile_text_fields(extracted))
        profile["intro_text"] = extracted.get("intro_text", "")
        profile["profile_text"] = extracted.get("profile_text", "")
        profile["contact_info"] = normalize_text(extracted.get("contact_info", ""))
        profile["connections"] = ""
        profile["followers"] = ""
        profile["scrape_status"] = "ok"
        profile["scrape_error"] = ""
    except Exception as exc:
        profile.update({
            "headline": "", "location": "", "intro_text": "", "about": "",
            "experience": "", "education": "", "skills": "", "contact_info": "",
            "email_candidates": [], "connections": "", "followers": "",
            "profile_text": "", "profile_sections_json": "[]",
            "scrape_status": "error", "scrape_error": f"{type(exc).__name__}: {exc}",
        })
    return profile


def find_node() -> str:
    candidates = [
        "node",
        r"C:\Users\yadav\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe",
    ]
    for candidate in candidates:
        try:
            result = subprocess.run([candidate, "--version"], capture_output=True, check=False)
            if result.returncode == 0:
                return candidate
        except OSError:
            continue
    raise FileNotFoundError("Node.js was not found for the Excel exporter")


def export_workbook(run_dir: Path, profiles: list[dict[str, Any]], summary: dict[str, Any]) -> Path:
    json_path = run_dir / "profiles.json"
    _atomic_json(json_path, profiles)
    _atomic_csv(run_dir / "profiles.csv", profiles)
    summary_path = run_dir / "profile_run_summary.json"
    _atomic_json(summary_path, summary)
    output_path = run_dir / "linkedin_profiles.xlsx"
    exporter = Path(__file__).with_name("export_xlsx.mjs")
    subprocess.run(
        [find_node(), str(exporter), str(json_path), str(output_path), str(summary_path)],
        cwd=str(Path(__file__).parent),
        check=True,
    )
    return output_path


def run(args: argparse.Namespace) -> Path:
    queries = load_queries(Path(args.query_file))
    if args.query:
        queries = [args.query]
    if not queries:
        raise ValueError("No active profile searches were found")
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_dir = Path(args.output_root) / "runs" / timestamp
    run_dir.mkdir(parents=True, exist_ok=False)
    started = datetime.now().isoformat(timespec="seconds")
    collector = ProfileCollector(
        output_dir=run_dir,
        max_cycles=args.max_cycles,
        end_confirmations=args.end_confirmations,
        growth_timeout=args.growth_timeout,
        max_profiles=args.max_profiles,
        headless=args.headless,
    )
    LOGGER.info("Starting profile export for %d search queries", len(queries))
    profiles, reports, status = collector.collect(queries)
    scraped: list[dict[str, Any]] = []
    # Re-open one persistent context for profile detail pages.
    if profiles:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                channel="chrome",
                headless=args.headless,
                args=["--start-maximized"],
                no_viewport=True,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                for index, seed in enumerate(profiles, 1):
                    LOGGER.info("Scraping profile %d/%d: %s", index, len(profiles), seed["profile_url"])
                    scraped.append(_scrape_profile(page, seed))
                    _atomic_json(run_dir / "profiles_partial.json", scraped)
                    _atomic_csv(run_dir / "profiles_partial.csv", scraped)
                    time.sleep(random.uniform(0.8, 1.8))
            except KeyboardInterrupt:
                status = "interrupted"
            finally:
                context.close()
    else:
        scraped = []

    finished = datetime.now().isoformat(timespec="seconds")
    summary = {
        "run_id": run_dir.name,
        "started_at": started,
        "finished_at": finished,
        "status": status,
        "queries": queries,
        "profiles_discovered": len(profiles),
        "profiles_scraped": len(scraped),
        "profiles_ok": sum(1 for row in scraped if row.get("scrape_status") == "ok"),
        "profiles_failed": sum(1 for row in scraped if row.get("scrape_status") == "error"),
        "search_reports": reports,
        "output_directory": str(run_dir),
    }
    output = export_workbook(run_dir, scraped, summary)
    _atomic_json(run_dir / "profile_run_summary.json", summary)
    LOGGER.info("Saved workbook: %s", output)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Export LinkedIn People profiles to Excel")
    parser.add_argument("--query-file", default=str(DEFAULT_QUERY_FILE))
    parser.add_argument("--query", help="Run one temporary People search")
    parser.add_argument("--list-queries", action="store_true")
    parser.add_argument("--output-root", default=str(Path(__file__).with_name("output")))
    parser.add_argument("--max-cycles", type=int, default=250)
    parser.add_argument("--end-confirmations", type=int, default=5)
    parser.add_argument("--growth-timeout", type=float, default=4.0)
    parser.add_argument("--max-profiles", type=int, default=None)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    if args.list_queries:
        for index, query in enumerate(load_queries(Path(args.query_file)), 1):
            print(f"{index}. {query}")
        return 0
    try:
        print(json.dumps({"xlsx": str(run(args))}, ensure_ascii=False))
        return 0
    except KeyboardInterrupt:
        LOGGER.warning("Stopped by user; atomic JSON/CSV partial files remain in the run folder")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
