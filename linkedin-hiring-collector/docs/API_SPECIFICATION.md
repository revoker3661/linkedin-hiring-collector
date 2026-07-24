# API & Internal Interface Specification (v1.1)

This document defines the external API interactions (Bright Data, DuckDuckGo, `linkedin-spider`), internal module interfaces, data models, trust scoring schemas, and dual-level deduplication schemas for the **LinkedIn Hiring Post Collector**.

---

## 1. Core Data Models

Every collector, processor, filter, and storage component communicates using standardized Python data structures (`TypedDict` or `dict`).

### 1.1 `RawPost` (Output from Collectors)
```python
{
    "post_url": str,           # Canonical URL of the LinkedIn post
    "text": str,               # Full or snippet text of the post
    "author_name": str,        # Name of the post author/recruiter
    "author_profile_url": str, # URL of author's profile (if available)
    "author_location": str,    # Location/headline of author (if available)
    "posted_date": str,        # Raw timestamp string or ISO string
    "source": str              # "linkedin-spider", "brightdata", or "duckduckgo"
}
```

### 1.2 `ProcessedLead` (Output after Processing, Filtering & Trust Scoring)
```python
{
    "recruiter_email": str,    # Primary extracted valid email (normalized lowercase)
    "all_emails": list[str],   # List of all extracted emails (if multiple)
    "recruiter_name": str,     # Author's name
    "job_role": str,           # Matched role keyword (e.g. "AI Engineer", "Python Developer")
    "post_url": str,           # Post URL
    "post_snippet": str,       # First 300 chars of the post text
    "is_india": bool,          # True if matched Indian geo-keywords
    "post_age_days": float,    # Exact/estimated age of post in days (-1 if unknown)
    "is_corporate_email": bool,# True if corporate domain, False if @gmail/@yahoo/etc.
    "trust_score": int,        # Quality score 0 - 100
    "review_needed": bool,     # True if free webmail OR trust_score < 60
    "scam_flags": list[str],   # List of warning reasons (e.g. ["course_promo", "comment_bait"])
    "source": str,             # Originating collector
    "collected_at": str        # ISO timestamp of when processed (UTC)
}
```

---

## 2. External API Specifications

### 2.1 `linkedin-spider` Library (Tier 1 Primary Source)
```python
from linkedin_spider import LinkedinSpider

scraper = LinkedinSpider(li_at_cookie=CONFIG["LI_AT_COOKIE"])
posts = scraper.search_posts(keywords='YOUR_SEARCH_QUERY')
```
* **Auth:** Enforces `LI_AT_COOKIE` string from a burner LinkedIn account session.
* **Rate Limits:** `random.uniform(5.0, 12.0)` seconds delay between query executions.

---

### 2.2 Bright Data Integration (Tier 2 Multi-Mode API)

#### Mode A: Web Scraper API (Post Enrichment Endpoint)
* **Endpoint:** `POST https://api.brightdata.com/datasets/v3/scrape?dataset_id=gd_l1viktl72bvl7bjuj0&format=json`
* **Headers:** `Authorization: Bearer <BRIGHTDATA_API_KEY>`, `Content-Type: application/json`
* **Payload:** `[{"url": "https://www.linkedin.com/posts/example-1"}]`
* **Returns:** Full post text, structured author information, exact ISO timestamps.

#### Mode B: SERP API / Web Unlocker (Search Fallback Endpoint)
* **Endpoint:** `POST https://api.brightdata.com/serp/req`
* **Payload:** `{"search_engine": "google", "q": "site:linkedin.com/posts \"Hiring\" \"AI Engineer\" \"gmail.com\" \"India\""}`
* **Returns:** Organic Google search results with title, link, and snippet text.

---

### 2.3 DuckDuckGo Search API (`duckduckgo-search`) (Tier 3 Zero-Risk Fallback)
```python
from duckduckgo_search import DDGS

with DDGS() as ddgs:
    results = ddgs.text(
        keywords='site:linkedin.com/posts "Hiring" "AI Engineer" "gmail.com" "India"',
        max_results=30
    )
```
* **Rate Limits:** Enforce minimum `3.0` seconds between search requests.

---

## 3. Internal Module Contracts

### 3.1 Trust & Quality Scoring Engine (`processors/trust_engine.py`)
```python
def evaluate_lead_trust(text: str, email: str, is_corporate: bool) -> tuple[int, bool, list[str]]:
    """
    Evaluates lead text and email domain.
    Returns:
        - trust_score: Integer 0 to 100
        - review_needed: Boolean (True if score < 60 or free webmail)
        - flags: List of detected warning flags (e.g. ['comment_bait', 'fee_mentioned'])
    """
```

### 3.2 Enhanced Filter Module (`processors/filters.py`)
```python
def parse_and_filter_post_age(posted_date: str, max_days: float = 4.0) -> tuple[bool, float]:
    """
    Parses ISO timestamps, relative strings ('2h ago', '3d ago', '4 days ago'), and epoch timestamps.
    Returns (is_valid_under_max_days, exact_age_in_days).
    If date unparseable, returns (True, -1.0).
    """

def check_india_location(post_text: str, author_location: str, location_keywords: list[str]) -> bool:
    """
    Checks post body, headline, and profile location string against 40+ Indian region keywords.
    """

def match_job_role(text: str, target_roles: list[str]) -> str:
    """
    Matches post text against target role keywords. Returns first matching role string.
    """
```

### 3.3 SQLite Storage Engine with Dual-Level Deduplication (`storage/database.py`)
```python
class LeadsDatabase:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_schema()

    def is_post_duplicate(self, email: str, post_url: str) -> bool:
        """Level 1 Dedup: Checks if exact email + post_url combination exists in SQLite."""

    def is_email_in_cooldown(self, email: str, cooldown_days: int = 14) -> tuple[bool, str]:
        """Level 2 Dedup: Checks if email was already processed within last N days. Returns (is_in_cooldown, last_seen_date)."""

    def save_lead(self, lead: ProcessedLead) -> tuple[bool, str]:
        """
        Inserts lead into SQLite.
        Returns:
            (success_bool, status_message) -> status_message in ["saved", "duplicate_post", "in_cooldown"]
        """

    def export_to_json(self, file_path: str) -> int:
        """Exports all qualified leads to JSON file."""

    def export_to_csv(self, file_path: str) -> int:
        """Exports all qualified leads to CSV with automation-ready headers."""

    def log_run_stats(self, stats: dict) -> void:
        """Logs collection run metrics into collection_runs table."""
```
