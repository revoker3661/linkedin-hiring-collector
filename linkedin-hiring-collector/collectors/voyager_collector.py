"""
collectors/voyager_collector.py

Uses LinkedIn's internal Voyager API (the same endpoint LinkedIn's own website calls)
to search posts by keyword. Requires: li_at cookie + JSESSIONID cookie.

This is the primary FREE collection method. No browser, no Selenium, no CSS selectors —
just clean HTTP requests that can never break due to DOM changes.
"""

import re
import time
import logging
import random
from datetime import datetime, timezone
from typing import Optional

import requests

from config import (
    LI_AT_COOKIE,
    JSESSIONID,
    VOYAGER_MAX_RESULTS,
    VOYAGER_RATE_LIMIT_SEC,
)

logger = logging.getLogger("LinkedInCollector.VoyagerCollector")


class VoyagerCollector:
    """
    Hits LinkedIn's internal Voyager /search/blended endpoint directly.
    Much faster and more reliable than any browser-based scraper.
    """

    BASE_URL = "https://www.linkedin.com/voyager/api"

    def __init__(self):
        self.session = requests.Session()
        self._setup_session()

    def is_configured(self) -> bool:
        return bool(LI_AT_COOKIE) and bool(JSESSIONID)

    def _setup_session(self):
        """Set up the requests session with LinkedIn-compatible headers."""
        csrf_token = JSESSIONID.replace('"', '') if JSESSIONID else ""
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/vnd.linkedin.normalized+json+2.1",
            "Accept-Language": "en-US,en;q=0.9",
            "csrf-token": csrf_token,
            "x-restli-protocol-version": "2.0.0",
            "x-li-lang": "en_US",
            "x-li-page-instance": "urn:li:page:d_flagship3_search_srp_content;",
            "Referer": "https://www.linkedin.com/search/results/content/",
            "x-li-track": '{"clientVersion":"1.13","osName":"web","timezoneOffset":5.5,"timezone":"Asia/Kolkata","deviceFormFactor":"DESKTOP","mpName":"voyager-web","displayDensity":1,"displayWidth":1920,"displayHeight":1080}',
        })
        self.session.cookies.set("li_at", LI_AT_COOKIE, domain=".linkedin.com")
        self.session.cookies.set("JSESSIONID", f'"{csrf_token}"', domain=".linkedin.com")

    def _search_posts(self, keywords: str, start: int = 0) -> Optional[dict]:
        """Make a single Voyager search API call."""
        # Build the exact URL LinkedIn's own website uses
        params = {
            "decorationId": "com.linkedin.voyager.deco.search.DecoratedSearchCluster-74",
            "count": min(VOYAGER_MAX_RESULTS, 50),
            "filters": "List(resultType->CONTENT)",
            "keywords": keywords,
            "origin": "GLOBAL_SEARCH_HEADER",
            "q": "all",
            "start": start,
            "queryContext": "List(spellCorrectionEnabled->true,relatedSearchesEnabled->true)",
        }
        try:
            response = self.session.get(
                f"{self.BASE_URL}/search/blended",
                params=params,
                timeout=20,
            )
            if response.status_code == 200:
                return response.json()
            elif response.status_code == 401:
                logger.error("Voyager API: 401 Unauthorized — li_at cookie has expired. Please refresh it.")
                return None
            elif response.status_code == 429:
                logger.warning("Voyager API: 429 Rate limited — sleeping 30s...")
                time.sleep(30)
                return None
            else:
                logger.warning(f"Voyager API: HTTP {response.status_code} for query '{keywords}'")
                return None
        except requests.RequestException as e:
            logger.error(f"Voyager API request error: {e}")
            return None

    def _extract_posts_from_response(self, data: dict) -> list[dict]:
        """Parse Voyager API response JSON and extract post data."""
        posts = []
        if not data:
            return posts

        # The response has 'elements' list, each element has 'hitInfo'
        elements = data.get("elements", [])
        for element in elements:
            try:
                # Navigate to content data
                hit_info = element.get("hitInfo", {})
                content = hit_info.get("com.linkedin.voyager.search.SearchContent", {})
                if not content:
                    continue

                # Get the article/activity data
                article = content.get("article", {})
                actor = content.get("actor", {})

                # Extract post URL (comes as urn:li:activity:XXXXXXXXX)
                entity_urn = content.get("entityUrn", "")
                post_urn = article.get("updateUrn", entity_urn)
                if post_urn:
                    activity_id = post_urn.split(":")[-1]
                    post_url = f"https://www.linkedin.com/feed/update/urn:li:activity:{activity_id}/"
                else:
                    continue

                # Extract post text
                text_obj = article.get("commentary", {}) or {}
                full_text = text_obj.get("text", "")
                if not full_text:
                    # Try alternate key
                    full_text = content.get("snippet", {}).get("text", "")
                if not full_text:
                    continue

                # Extract author info
                actor_name = ""
                actor_headline = ""
                actor_data = actor.get("urn", "")
                name_obj = actor.get("name", {})
                if isinstance(name_obj, dict):
                    actor_name = name_obj.get("text", "")
                elif isinstance(name_obj, str):
                    actor_name = name_obj

                headline_obj = actor.get("subtext", {})
                if isinstance(headline_obj, dict):
                    actor_headline = headline_obj.get("text", "")

                # Extract published timestamp
                published_at = content.get("dashEntityUrn", "")
                timestamp_ms = article.get("createdAt") or content.get("publishedAt", 0)
                if timestamp_ms:
                    dt = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)
                    posted_date = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                    age_days = (datetime.now(timezone.utc) - dt).days
                else:
                    posted_date = "unknown"
                    age_days = -1

                posts.append({
                    "post_url": post_url,
                    "full_post": full_text,
                    "text": full_text,
                    "author_name": actor_name or "LinkedIn Recruiter",
                    "author_role": actor_headline or "Hiring Contact",
                    "posted_date": posted_date,
                    "age_days": age_days,
                    "source": "voyager_api",
                })

            except Exception as e:
                logger.debug(f"Error parsing Voyager element: {e}")
                continue

        return posts

    def collect(self, queries: list[str]) -> list[dict]:
        """Run all search queries and return raw post data."""
        if not self.is_configured():
            logger.warning(
                "Voyager collector skipped — LI_AT_COOKIE and/or JSESSIONID not set in .env. "
                "Add them and run again for the best results."
            )
            return []

        logger.info(f"Starting Voyager API collection across {len(queries)} queries...")
        all_posts = []
        seen_urls = set()

        for idx, query in enumerate(queries, 1):
            logger.info(f"  [{idx}/{len(queries)}] Voyager search: {query!r}")
            data = self._search_posts(query)
            posts = self._extract_posts_from_response(data)

            fresh = 0
            for post in posts:
                url = post["post_url"]
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                all_posts.append(post)
                fresh += 1

            logger.info(f"    → {fresh} posts found (total so far: {len(all_posts)})")

            # Rate limiting — be gentle with LinkedIn
            sleep_time = VOYAGER_RATE_LIMIT_SEC + random.uniform(0, 3)
            time.sleep(sleep_time)

        logger.info(f"Voyager collection done. Total raw posts: {len(all_posts)}")
        return all_posts
