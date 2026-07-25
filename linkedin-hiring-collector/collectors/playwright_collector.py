import os
import json
import time
import random
import logging
from typing import List, Dict, Any
from pathlib import Path
from datetime import datetime

from collectors.base_collector import BaseCollector
from config import SEARCH_QUERIES

logger = logging.getLogger("LinkedInCollector.Playwright")

# Import Playwright (will fail gracefully if not installed)
try:
    from playwright.sync_api import sync_playwright, Page, TimeoutError as PlaywrightTimeout
except ImportError:
    sync_playwright = None

class PlaywrightCollector(BaseCollector):
    """
    A 100% free local scraper using Playwright and a persistent Chrome profile.
    It simulates human browsing on LinkedIn to avoid blocks.
    """
    
    def __init__(self, max_scrolls: int = 50, timeframe: str = "past-week"):
        super().__init__(name="Playwright Local")
        self.profile_dir = Path("storage/chrome_profile").absolute()
        self.max_scrolls = max_scrolls
        self.timeframe = timeframe
        
        if sync_playwright is None:
            logger.error("Playwright is not installed. Please run: pip install playwright && playwright install chromium")
            raise ImportError("Playwright is required for this collector.")

    def collect(self) -> List[Dict[str, Any]]:
        all_posts = []
        logger.info(f"Starting Playwright local collector across {len(SEARCH_QUERIES)} queries...")
        
        with sync_playwright() as p:
            # Launch persistent context to keep login session
            logger.info(f"Launching Chrome with profile at {self.profile_dir}")
            
            # Need to specify user data dir for persistent login
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=False, # MUST be False to avoid instant bot block on LinkedIn
                args=["--start-maximized"],
                no_viewport=True
            )
            
            page = context.new_page()
            
            # Check if logged in
            logger.info("Checking LinkedIn login status...")
            page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
            time.sleep(3)
            
            if "linkedin.com/login" in page.url or "linkedin.com/signup" in page.url or "authwall" in page.url:
                logger.error("You are NOT logged in to LinkedIn!")
                logger.error("Please run 'python setup_playwright.py' first to log in manually.")
                context.close()
                return []
                
            logger.info("Successfully logged in. Starting searches...")
            
            for idx, query in enumerate(SEARCH_QUERIES, 1):
                logger.info(f"[{idx}/{len(SEARCH_QUERIES)}] Local Search: '{query}'")
                posts = self._search_query(page, query)
                all_posts.extend(posts)
                
                # Human delay between queries
                delay = random.uniform(1.5, 3.0)
                logger.debug(f"Waiting {delay:.1f}s before next query...")
                time.sleep(delay)
                
            context.close()
            
        logger.info(f"Local collection complete. Fetched {len(all_posts)} raw posts.")
        return all_posts
        
    def _search_query(self, page: Page, query: str) -> List[Dict[str, Any]]:
        # Format the LinkedIn search URL for posts, sorted by date (latest)
        from urllib.parse import quote
        url = f"https://www.linkedin.com/search/results/content/?datePosted=%22{self.timeframe}%22&keywords={quote(query)}&origin=FACETED_SEARCH&sortBy=%22date_posted%22"
        
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(random.uniform(1.0, 2.0))
        except PlaywrightTimeout:
            logger.warning(f"Timeout loading search page for: {query}")
            return []
            
        # Check for no results
        if page.locator("h2:has-text('No results found')").is_visible():
            logger.info("No results found for this query.")
            return []
            
        posts_data = []
        
        # Initial wait for page to fully load content
        time.sleep(2.5)
        
        # Scroll down to load posts — CORRECT ORDER: scroll first, then count
        last_count = 0
        consecutive_same_count = 0
        
        for scroll in range(self.max_scrolls):
            # Step 1: Scroll down using human-like micro-scrolls FIRST
            for _ in range(5):
                page.mouse.wheel(0, 400)
                time.sleep(0.12)
            
            # Step 2: Wait for LinkedIn to load newly triggered posts
            time.sleep(random.uniform(0.8, 1.5))
            
            # Step 3: Click any "see more" buttons to expand full post text
            see_more_buttons = page.locator("button.see-more-text").all()
            for btn in see_more_buttons:
                try:
                    if btn.is_visible():
                        btn.click()
                        time.sleep(0.05)
                except Exception:
                    pass
            
            # Step 4: Count posts NOW (after scrolling + waiting)
            current_count = page.locator("div[role='listitem']").count()
            logger.info(f"  Scroll {scroll+1}: {current_count} posts loaded so far...")
            
            # Step 5: Check if we hit the target
            if current_count >= 150:
                logger.info(f"  ✅ Target of 150 posts reached ({current_count}). Moving on.")
                last_count = current_count
                break
            
            # Step 6: Detect if count is stuck
            if current_count == last_count:
                consecutive_same_count += 1
                logger.info(f"  ⚠️ Count stuck at {current_count} (streak: {consecutive_same_count})")
                
                # Bounce recovery every 3 stuck scrolls to re-trigger lazy loading
                if consecutive_same_count % 3 == 0:
                    logger.info("  🔁 Bounce recovery triggered...")
                    page.mouse.wheel(0, -800)
                    time.sleep(0.6)
                    page.mouse.wheel(0, 1200)
                    time.sleep(2.0)
                    current_count = page.locator("div[role='listitem']").count()
                    logger.info(f"  After bounce: {current_count} posts")
                    
                # Hard stop if stuck for too long
                if consecutive_same_count >= 12:
                    logger.info(f"  🛑 Exhausted all posts at {current_count}. Moving on.")
                    last_count = current_count
                    break
            else:
                # New posts loaded — reset streak
                consecutive_same_count = 0
                
            last_count = current_count
            
        logger.info(f"Found {last_count} posts on page. Extracting data...")
        
        # Now extract the data from all loaded posts
        post_locators = page.locator("div[role='listitem']").all()
        for i, post_loc in enumerate(post_locators):
            try:
                # Scroll post into view just in case
                post_loc.scroll_into_view_if_needed()
                
                # Get text (use text_content to get hidden text without clicking "see more")
                text_loc = post_loc.locator("[data-testid='expandable-text-box']")
                text = text_loc.text_content() if text_loc.count() > 0 else ""
                
                # Extract details from inner text lines
                lines = [line.strip() for line in post_loc.inner_text().split("\n") if line.strip()]
                author_name = "Unknown"
                author_role = ""
                age_str = ""
                
                if "Feed post" in lines:
                    idx = lines.index("Feed post")
                    if idx + 1 < len(lines):
                        author_name = lines[idx + 1]
                    if idx + 2 < len(lines):
                        if "•" in lines[idx + 2]:
                            if idx + 3 < len(lines):
                                author_role = lines[idx + 3]
                        else:
                            author_role = lines[idx + 2]
                
                for line in lines:
                    if " •" in line and ("m •" in line or "h •" in line or "d •" in line or "w •" in line):
                        age_str = line
                        break
                
                # Extract post URL (or fallback to author profile link)
                post_url = ""
                author_profile_url = ""
                try:
                    for link in post_loc.locator("a").all():
                        href = link.get_attribute("href") or ""
                        if href.startswith("/"):
                            href = f"https://www.linkedin.com{href}"
                        if "/feed/update" in href or "/posts/" in href:
                            post_url = href
                            break
                        elif "/in/" in href and not author_profile_url:
                            author_profile_url = href
                except Exception:
                    pass
                
                final_url = post_url or author_profile_url
                
                if not text:
                    continue
                    
                # Parse age
                age_days = 0
                if "h" in age_str or "m" in age_str:
                    age_days = 0
                elif "d" in age_str:
                    try:
                        age_days = int(age_str.split("d")[0].strip())
                    except:
                        pass
                elif "w" in age_str:
                    try:
                        age_days = int(age_str.split("w")[0].strip()) * 7
                    except:
                        pass
                
                posts_data.append({
                    "full_post": text,
                    "author_name": author_name,
                    "author_role": author_role,
                    "post_url": final_url.split("?")[0] if final_url else "",
                    "age_days": age_days,
                    "posted_date": "recent",
                    "source": "playwright_local"
                })
            except Exception as e:
                logger.debug(f"Failed to extract a post: {e}")
                
        return posts_data
