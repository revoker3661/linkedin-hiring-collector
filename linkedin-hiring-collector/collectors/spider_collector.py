"""
Tier 1 Collector: linkedin-spider Direct Keyword Post Search Collector.
Executes keyword-based post searches using a burner account li_at cookie session.
Replicates typing "Hiring" AND "AI Engineer" AND "gmail.com" programmatically.
"""

import time
import random
import logging
from typing import List, Dict, Any
from collectors.base_collector import BaseCollector
from config import LI_AT_COOKIE, SEARCH_QUERIES, SPIDER_RATE_LIMIT_MIN_SEC, SPIDER_RATE_LIMIT_MAX_SEC

logger = logging.getLogger("LinkedInCollector.SpiderCollector")

class SpiderCollector(BaseCollector):
    def __init__(self, li_at_cookie: str = LI_AT_COOKIE):
        super().__init__(name="linkedin-spider")
        self.li_at_cookie = li_at_cookie

    def collect(self, queries: List[str] = None) -> List[Dict[str, Any]]:
        """Executes direct post searches via linkedin-spider."""
        if not self.li_at_cookie or "YOUR_BURNER_LI_AT_COOKIE" in self.li_at_cookie:
            logger.warning("LI_AT_COOKIE is not configured in config.py. Skipping linkedin-spider collector.")
            return []

        try:
            from linkedin_spider import LinkedinSpider
        except ImportError:
            logger.error("linkedin-spider library is not installed. Skipping linkedin-spider collector.")
            return []

        search_queries = queries if queries else SEARCH_QUERIES
        raw_posts = []
        seen_urls = set()

        logger.info(f"Starting linkedin-spider collection across {len(search_queries)} queries...")

        try:
            from linkedin_spider import ScraperConfig
            from linkedin_spider import LinkedinSpider
            import urllib.parse
            import time

            config = ScraperConfig(headless=True)
            scraper = LinkedinSpider(li_at_cookie=self.li_at_cookie, config=config)
        except Exception as e:
            logger.error(f"Failed to initialize LinkedinSpider with li_at cookie: {e}")
            return []

        for idx, query in enumerate(search_queries, 1):
            logger.info(f"[{idx}/{len(search_queries)}] Searching LinkedIn natively for: {query}")
            try:
                encoded_query = urllib.parse.quote(query)
                search_url = f"https://www.linkedin.com/search/results/content/?keywords={encoded_query}&datePosted=%22past-week%22"
                scraper.search_scraper.navigate_to_url(search_url)
                time.sleep(3.5)
                
                # Scroll exactly 6 times to load ~15-20 posts natively (12 seconds)
                for attempt in range(6):
                    scraper.driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                    time.sleep(1.8)
                
                # Resilient JS Extraction: Find post URLs and climb DOM to isolate the post container (100% CSS-independent)
                js_extract = """
                    let results = [];
                    let links = Array.from(document.querySelectorAll('a')).filter(a => a.href.includes('urn:li:activity'));
                    
                    for (let a of links) {
                        let current = a;
                        let postUrl = a.href.split('?')[0];
                        
                        // Walk up the DOM until the parent contains a DIFFERENT post URL
                        while (current.parentElement) {
                            let parent = current.parentElement;
                            let parentLinks = Array.from(parent.querySelectorAll('a')).filter(l => l.href.includes('urn:li:activity'));
                            let hasOtherPost = parentLinks.some(l => l.href.split('?')[0] !== postUrl);
                            
                            if (hasOtherPost || parent.tagName === 'BODY') {
                                break; // Stop! The current element is the isolated post container.
                            }
                            current = parent;
                        }
                        
                        if (current && current.innerText && current.innerText.length > 50) {
                            results.push({url: postUrl, text: current.innerText});
                        }
                    }
                    
                    // Deduplicate by URL (keep the longest text version for safety)
                    let uniquePosts = new Map();
                    for (let r of results) {
                        if (!uniquePosts.has(r.url) || uniquePosts.get(r.url).text.length < r.text.length) {
                            uniquePosts.set(r.url, r);
                        }
                    }
                    return Array.from(uniquePosts.values());
                """
                extracted_posts = scraper.driver.execute_script(js_extract)
                
                count = 0
                for p in (extracted_posts or []):
                    url = p['url'].split('?')[0].strip()
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    
                    text = p['text']
                    lines = [line.strip() for line in text.split('\\n') if line.strip()]
                    
                    # Heuristic parsing to find the date and separate author info from post body
                    author = lines[0] if len(lines) > 0 else "LinkedIn Recruiter"
                    role = lines[1] if len(lines) > 1 else "Hiring Contact"
                    
                    # Find the exact date line (e.g. "3d • Edited", "5h", "1w")
                    date_str = "recent"
                    body_start_idx = 2
                    import re
                    for i, line in enumerate(lines[:8]):
                        if re.match(r'^(\d+[hdwmy])(?:\s*•)?', line) or '•' in line:
                            date_match = re.match(r'^(\d+[hdwmy])', line)
                            if date_match:
                                date_str = date_match.group(1)
                            body_start_idx = i + 1
                            break
                            
                    # Enforce strict 4-day limit
                    if date_str != "recent":
                        # If it contains w, m, y (weeks, months, years) -> completely discard
                        if any(char in date_str for char in ['w', 'm', 'y']):
                            logger.debug(f"Discarding post too old: {date_str} -> {url}")
                            continue
                            
                        # If it contains d (days), ensure it is <= 4
                        if 'd' in date_str:
                            try:
                                days = int(date_str.replace('d', ''))
                                if days > 4:
                                    logger.debug(f"Discarding post too old: {days} days -> {url}")
                                    continue
                            except ValueError:
                                pass

                    full_post = "\\n".join(lines[body_start_idx:])
                    if len(full_post) < 10:
                        full_post = text  # fallback

                    raw_posts.append({
                        "post_url": url,
                        "text": full_post,
                        "full_post": full_post,
                        "author_name": author,
                        "author_role": role,
                        "author_location": "India",
                        "posted_date": date_str,
                        "source": "linkedin-spider-custom"
                    })
                    count += 1
                logger.info(f"  -> Extracted {count} fresh posts natively from DOM.")
            except Exception as e:
                logger.warning(f"  -> Error natively scraping '{query}': {e}")

            # Randomized rate limiting delay
            jitter = random.uniform(2.0, 4.0)
            logger.debug(f"Sleeping for {jitter:.2f}s jitter delay...")
            time.sleep(jitter)

        try:
            scraper.close()
        except Exception:
            pass

        logger.info(f"linkedin-spider collection finished. Total raw posts found: {len(raw_posts)}")
        return raw_posts
