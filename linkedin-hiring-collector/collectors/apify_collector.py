"""
collectors/apify_collector.py

Uses the harvestapi/linkedin-post-search Apify actor.
Confirmed working: 3.5M total runs, 4.94/5 rating, 908K successes last month.
Cost: ~$0.20 per run of 10 posts (well within free $5/month tier).

Data fields returned by this actor:
  - content         : full post text
  - linkedinUrl     : post URL
  - author.name     : recruiter name
  - author.info     : recruiter headline
  - author.linkedinUrl : recruiter profile URL
  - postedAt.timestamp : Unix ms timestamp
  - postedAt.date   : ISO datetime string
  - postedAt.postedAgoShort : "3d", "1d" etc.
"""

import logging
import time
import requests
from datetime import datetime, timezone
from typing import Optional

from config import (
    APIFY_API_TOKEN,
    APIFY_ACTOR_ID,
    APIFY_MAX_RESULTS,
)

logger = logging.getLogger("LinkedInCollector.ApifyCollector")

APIFY_BASE = "https://api.apify.com/v2"


class ApifyCollector:
    """
    Calls harvestapi/linkedin-post-search via direct HTTP to Apify's REST API.
    Avoids apify_client version compatibility issues entirely.
    """

    def __init__(self):
        self.headers = {"Authorization": f"Bearer {APIFY_API_TOKEN}"}

    def is_configured(self) -> bool:
        return bool(APIFY_API_TOKEN)

    def _start_run(self, query: str) -> Optional[str]:
        """Start an actor run and return the run ID."""
        actor_path = APIFY_ACTOR_ID.replace("/", "~")
        url = f"{APIFY_BASE}/acts/{actor_path}/runs"
        payload = {
            "searchQueries": [query],
            "maxResults": APIFY_MAX_RESULTS,
        }
        try:
            r = requests.post(url, json=payload, headers=self.headers, timeout=30)
            if r.status_code in (200, 201):
                return r.json().get("data", {}).get("id")
            else:
                logger.error(f"Apify start run error: HTTP {r.status_code} — {r.text[:200]}")
                return None
        except Exception as e:
            logger.error(f"Apify start run exception: {e}")
            return None

    def _wait_for_run(self, run_id: str, max_wait_secs: int = 180) -> Optional[dict]:
        """Poll until run completes or timeout."""
        url = f"{APIFY_BASE}/actor-runs/{run_id}"
        waited = 0
        while waited < max_wait_secs:
            time.sleep(10)
            waited += 10
            try:
                r = requests.get(url, headers=self.headers, timeout=15)
                if r.status_code == 200:
                    data = r.json().get("data", {})
                    status = data.get("status", "RUNNING")
                    if status == "SUCCEEDED":
                        return data
                    elif status in ("FAILED", "ABORTED", "TIMED-OUT"):
                        logger.warning(f"Apify run {run_id} ended with status: {status}")
                        return None
                    # else still running — keep polling
            except Exception as e:
                logger.debug(f"Poll error: {e}")
        logger.warning(f"Apify run {run_id} timed out after {max_wait_secs}s")
        return None

    def _get_items(self, dataset_id: str) -> list[dict]:
        """Fetch all items from the result dataset."""
        url = f"{APIFY_BASE}/datasets/{dataset_id}/items"
        try:
            r = requests.get(
                url,
                params={"limit": APIFY_MAX_RESULTS},
                headers=self.headers,
                timeout=30
            )
            if r.status_code == 200:
                return r.json()
            else:
                logger.error(f"Apify dataset fetch error: HTTP {r.status_code}")
                return []
        except Exception as e:
            logger.error(f"Apify dataset fetch exception: {e}")
            return []

    def _normalize_item(self, item: dict) -> Optional[dict]:
        """Map harvestapi field names to our standard schema."""
        try:
            text = item.get("content", "").strip()
            if not text:
                return None

            url = (item.get("linkedinUrl") or item.get("shareLinkedinUrl") or "").split("?")[0].strip()
            if not url or "linkedin.com" not in url:
                return None

            # Author info
            author = item.get("author", {}) or {}
            author_name = author.get("name", "LinkedIn Recruiter")
            author_role = (author.get("info") or author.get("headline") or "Hiring Contact")
            # Truncate long headline
            if len(author_role) > 120:
                author_role = author_role[:120] + "..."

            # Date parsing from postedAt object
            posted_at = item.get("postedAt", {}) or {}
            posted_date = "unknown"
            age_days = -1

            if isinstance(posted_at, dict):
                ts_ms = posted_at.get("timestamp")
                iso_date = posted_at.get("date", "")
                ago_short = posted_at.get("postedAgoShort", "")  # e.g. "3d", "1w"

                if ts_ms:
                    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
                    posted_date = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                    age_days = (datetime.now(timezone.utc) - dt).days
                elif iso_date:
                    dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
                    posted_date = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                    age_days = (datetime.now(timezone.utc) - dt).days
                elif ago_short:
                    # Parse "3d" → 3, "1w" → 7
                    if ago_short.endswith("d"):
                        try:
                            age_days = int(ago_short[:-1])
                        except ValueError:
                            pass
                    elif ago_short.endswith("w"):
                        try:
                            age_days = int(ago_short[:-1]) * 7
                        except ValueError:
                            pass

            return {
                "post_url":    url,
                "full_post":   text,
                "text":        text,
                "author_name": author_name,
                "author_role": author_role,
                "posted_date": posted_date,
                "age_days":    age_days,
                "source":      "apify_harvestapi",
            }
        except Exception as e:
            logger.debug(f"Normalize error: {e}")
            return None

    def collect(self, queries: list[str]) -> list[dict]:
        """Run all search queries and return normalized posts."""
        if not self.is_configured():
            logger.warning(
                "Apify collector skipped — APIFY_API_TOKEN not set in .env. "
                "Sign up free at https://apify.com and add your token."
            )
            return []

        logger.info(f"Starting Apify (harvestapi) collection across {len(queries)} queries...")
        all_posts = []
        seen_urls = set()

        for idx, query in enumerate(queries, 1):
            logger.info(f"  [{idx}/{len(queries)}] Apify search: {query!r}")

            run_id = self._start_run(query)
            if not run_id:
                logger.warning(f"    Could not start run for: {query!r}")
                continue

            logger.info(f"    Run started: {run_id} — waiting up to 3 min...")
            run_data = self._wait_for_run(run_id, max_wait_secs=180)
            if not run_data:
                logger.warning(f"    Run did not succeed for: {query!r}")
                continue

            dataset_id = run_data.get("defaultDatasetId")
            if not dataset_id:
                continue

            items = self._get_items(dataset_id)
            cost = run_data.get("usageTotalUsd", 0)
            logger.info(f"    Got {len(items)} raw items (cost: ${cost:.4f})")

            fresh = 0
            for item in items:
                normalized = self._normalize_item(item)
                if not normalized:
                    continue
                url = normalized["post_url"]
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                all_posts.append(normalized)
                fresh += 1

            logger.info(f"    {fresh} new unique posts (total: {len(all_posts)})")
            time.sleep(2)  # Brief pause between runs

        logger.info(f"Apify collection done. Total raw posts: {len(all_posts)}")
        return all_posts
