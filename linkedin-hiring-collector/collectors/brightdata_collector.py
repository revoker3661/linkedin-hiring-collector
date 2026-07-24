"""
Tier 2 Collector: Bright Data Multi-Mode Collector & Enrichment Engine.
Mode A: Post Enrichment Endpoint (POST /datasets/v3/scrape) -> Fetches full text for post URLs.
Mode B: SERP API Search Fallback (POST /serp/req) -> Executes Google Dorks via managed proxies.
"""

import time
import requests
import logging
from typing import List, Dict, Any
from collectors.base_collector import BaseCollector
from config import BRIGHTDATA_API_KEY, BRIGHTDATA_POSTS_DATASET_ID, DDG_DORK_QUERIES

logger = logging.getLogger("LinkedInCollector.BrightDataCollector")

class BrightDataCollector(BaseCollector):
    def __init__(self, api_key: str = BRIGHTDATA_API_KEY, dataset_id: str = BRIGHTDATA_POSTS_DATASET_ID):
        super().__init__(name="BrightData")
        self.api_key = api_key
        self.dataset_id = dataset_id
        self.scrape_url = "https://api.brightdata.com/datasets/v3/scrape"
        self.serp_url = "https://api.brightdata.com/serp/req"

    def is_configured(self) -> bool:
        """Returns True if Bright Data API key is configured."""
        return bool(self.api_key) and "YOUR_BRIGHTDATA" not in self.api_key

    def enrich_posts(self, post_urls: List[str]) -> List[Dict[str, Any]]:
        """
        Mode A: Enrichment Endpoint.
        Accepts a list of post URLs and fetches full structured JSON data from Bright Data.
        """
        if not self.is_configured() or not post_urls:
            if not self.is_configured():
                logger.debug("Bright Data API key not configured. Skipping post enrichment.")
            return []

        logger.info(f"Enriching {len(post_urls)} post URLs via Bright Data Web Scraper API...")
        enriched_posts = []

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        # Batch URLs into chunks of 20
        batch_size = 20
        for i in range(0, len(post_urls), batch_size):
            batch = post_urls[i:i + batch_size]
            payload = [{"url": u} for u in batch]
            params = {"dataset_id": self.dataset_id, "format": "json"}

            try:
                response = requests.post(self.scrape_url, headers=headers, params=params, json=payload, timeout=30)
                if response.status_code == 200:
                    results = response.json()
                    for item in (results or []):
                        if isinstance(item, dict):
                            author_info = item.get("author", {})
                            author_name = author_info.get("name") if isinstance(author_info, dict) else "LinkedIn Recruiter"
                            
                            enriched_posts.append({
                                "post_url": item.get("url") or item.get("input_url", ""),
                                "text": item.get("post_text") or item.get("text") or item.get("content", ""),
                                "author_name": author_name,
                                "author_location": "India",
                                "posted_date": item.get("date_posted") or item.get("timestamp") or "recent",
                                "source": "brightdata"
                            })
                    logger.info(f"  -> Successfully enriched batch {i//batch_size + 1}: {len(results)} items.")
                else:
                    logger.warning(f"Bright Data scrape returned status {response.status_code}: {response.text}")
            except Exception as e:
                logger.error(f"Error enriching batch via Bright Data: {e}")

            time.sleep(1.5)

        return enriched_posts

    def collect(self, queries: List[str] = None) -> List[Dict[str, Any]]:
        """
        Mode B: SERP Fallback Search.
        Executes Google Dork queries using Bright Data SERP API.
        """
        if not self.is_configured():
            logger.warning("Bright Data API key not configured. Skipping Bright Data collector.")
            return []

        search_queries = queries if queries else DDG_DORK_QUERIES
        raw_posts = []
        seen_urls = set()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        logger.info(f"Starting Bright Data SERP collection across {len(search_queries)} queries...")

        for idx, query in enumerate(search_queries, 1):
            logger.info(f"[{idx}/{len(search_queries)}] Bright Data SERP Query: {query}")
            payload = {
                "search_engine": "google",
                "q": query,
                "num": 20
            }

            try:
                response = requests.post(self.serp_url, headers=headers, json=payload, timeout=25)
                if response.status_code == 200:
                    data = response.json()
                    organic = data.get("organic", [])
                    count = 0
                    for item in organic:
                        raw_url = item.get("link", "").strip()
                        if not raw_url:
                            continue
                        url = raw_url.split("?")[0].split("#")[0].strip()
                        title = item.get("title", "")
                        snippet = item.get("snippet", "")

                        if not url or url in seen_urls:
                            continue

                        if "linkedin.com/posts" not in url and "linkedin.com/feed/update" not in url:
                            continue

                        seen_urls.add(url)
                        count += 1

                        raw_posts.append({
                            "post_url": url,
                            "text": f"{title}\n{snippet}",
                            "author_name": "LinkedIn User",
                            "author_location": "India",
                            "posted_date": "recent",
                            "source": "brightdata_serp"
                        })
                    logger.info(f"  -> Extracted {count} post URLs from Bright Data SERP.")
                else:
                    logger.warning(f"Bright Data SERP status {response.status_code}: {response.text}")
            except Exception as e:
                logger.error(f"Error calling Bright Data SERP: {e}")

            time.sleep(2.0)

        logger.info(f"Bright Data collection finished. Total raw posts found: {len(raw_posts)}")
        return raw_posts
