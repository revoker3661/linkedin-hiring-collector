"""
Tier 3 Collector: DuckDuckGo Public Dork Collector.
Zero-risk, zero-cost search engine indexing collector targeting linkedin.com/posts.
"""

import time
import logging
from typing import List, Dict, Any
from collectors.base_collector import BaseCollector
from config import DDG_DORK_QUERIES, DDG_RATE_LIMIT_SEC

logger = logging.getLogger("LinkedInCollector.DDGCollector")

class DDGCollector(BaseCollector):
    def __init__(self, delay_sec: float = DDG_RATE_LIMIT_SEC):
        super().__init__(name="DuckDuckGo")
        self.delay_sec = delay_sec

    def collect(self, queries: List[str] = None) -> List[Dict[str, Any]]:
        """Executes DuckDuckGo search queries and maps results to RawPost dicts."""
        DDGS = None
        try:
            from ddgs import DDGS
        except ImportError:
            try:
                from duckduckgo_search import DDGS
            except ImportError:
                logger.error("Neither 'ddgs' nor 'duckduckgo-search' library is installed. Skipping DDG collector.")
                return []

        search_queries = queries if queries else DDG_DORK_QUERIES
        raw_posts = []
        seen_urls = set()

        logger.info(f"Starting DuckDuckGo collection across {len(search_queries)} queries...")

        with DDGS() as ddgs:
            for idx, query in enumerate(search_queries, 1):
                logger.info(f"[{idx}/{len(search_queries)}] Executing DDG Dork: {query}")
                try:
                    results = ddgs.text(query, max_results=50)
                    count = 0
                    for item in (results or []):
                        raw_url = item.get("href", "").strip()
                        if not raw_url or "linkedin.com" not in raw_url:
                            continue
                        
                        url = raw_url.split("?")[0].split("#")[0].strip()
                        if not url or url in seen_urls:
                            continue

                        title = item.get("title", "")
                        snippet = item.get("body", "")

                        seen_urls.add(url)
                        count += 1
                        
                        raw_posts.append({
                            "post_url": url,
                            "text": f"{title}\n{snippet}",
                            "author_name": "LinkedIn User",
                            "author_location": "India",
                            "posted_date": "recent",  # Snippets lack exact timestamp
                            "source": "duckduckgo"
                        })
                    logger.info(f"  -> Extracted {count} post URLs from DDG.")
                except Exception as e:
                    logger.warning(f"  -> Error executing DDG search query '{query}': {e}")
                
                time.sleep(self.delay_sec)

        logger.info(f"DuckDuckGo Collection finished. Total raw posts found: {len(raw_posts)}")
        return raw_posts
