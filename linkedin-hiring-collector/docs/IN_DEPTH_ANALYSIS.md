# In-Depth Research & Technical Analysis (v1.1)

This document provides an exhaustive deep-dive into the technical challenges, anti-detection mechanics, deduplication strategies, date parsing algorithms, and scam mitigation techniques implemented in the **LinkedIn Hiring Post Collector**.

---

## 1. Anti-Bot Landscape & Multi-Tier Resilience Architecture

Scraping LinkedIn post data in 2026 presents three main technical hurdles:
1. **Dynamic GraphQL & DOM Mutations:** Class names and internal endpoint IDs change continuously.
2. **Behavioral Request Profiling:** Burst requests from single IP origins or static browser headers trigger CAPTCHA walls or account lockouts.
3. **Session Binding & IP Verification:** LinkedIn matches `li_at` session cookies with client IP fingerprints.

### Our Multi-Tier Architecture Solution

```mermaid
graph TD
    subgraph "Tier 1: Real-Time Direct Search"
        T1["linkedin-spider<br/>Burner li_at Cookie<br/>Random Jitter 5-12s"]
    end

    subgraph "Tier 2: Cloud Proxy & Enrichment"
        T2["Bright Data API<br/>5000 Free Credits/mo<br/>Mode A: Post Enrichment<br/>Mode B: SERP Search Fallback"]
    end

    subgraph "Tier 3: Zero-Risk Index Search"
        T3["DuckDuckGo Dorking<br/>duckduckgo-search<br/>Zero Ban Risk, $0 Cost"]
    end

    T1 --> P["Processing & Filtering Pipeline"]
    T2 --> P
    T3 --> P
```

* **Tier 1 (`linkedin-spider`):** Performs native keyword searches on LinkedIn using a burner account `li_at` cookie. Protected by randomized jitter delays (`5s - 12s`).
* **Tier 2 (Bright Data API):** 
  * *Enrichment Mode:* Takes truncated post URLs found via Tier 3/1 and fetches complete post JSON (author, full body, exact date).
  * *SERP Mode:* Uses Bright Data Web Unlocker/SERP API to run Google Dorks (`site:linkedin.com/posts ...`) through managed residential proxies if local IP addresses get rate-limited.
* **Tier 3 (`duckduckgo-search`):** Programmatically queries DuckDuckGo for public LinkedIn posts. Requires zero credentials and poses zero ban risk.

---

## 2. Advanced Date Parsing (The Strict 4-Day Window)

### Date Format Matrix
LinkedIn data extraction sources yield timestamps in four primary formats:
1. **Relative Strings:** `"2h ago"`, `"1d ago"`, `"3 days ago"`, `"4d"`, `"1w ago"`, `"2mo ago"`.
2. **ISO 8601 Timestamps:** `"2026-07-21T14:22:10Z"`, `"2026-07-20T08:00:00+05:30"`.
3. **Epoch Timestamps:** Unix epoch seconds or milliseconds (`1721500000` or `1721500000000`).
4. **Missing Timestamps:** Search snippets that lack timestamp strings.

### Normalization & Validation Logic (`parse_and_filter_post_age`)

```python
import re
from datetime import datetime, timezone, timedelta

def parse_and_filter_post_age(posted_date: str, max_days: float = 4.0) -> tuple[bool, float]:
    """
    Parses various date formats and validates if post age <= max_days.
    Returns (is_valid, age_in_days).
    """
    if not posted_date or not isinstance(posted_date, str):
        return True, -1.0  # Retain unparseable posts with date_unknown flag

    cleaned = posted_date.strip().lower()
    now_utc = datetime.now(timezone.utc)

    # 1. Relative string parsing (hours, minutes, days)
    match_h = re.search(r'(\d+)\s*(m|min|minute|h|hr|hour)s?\s*ago', cleaned)
    if match_h:
        val = int(match_h.group(1))
        age_days = val / 24.0 if 'h' in match_h.group(2) else val / (24.0 * 60)
        return age_days <= max_days, round(age_days, 2)

    match_d = re.search(r'(\d+)\s*(d|day)s?\s*ago', cleaned)
    if match_d:
        age_days = float(match_d.group(1))
        return age_days <= max_days, age_days

    match_older = re.search(r'(\d+)\s*(w|wk|week|mo|month|y|yr|year)s?\s*ago', cleaned)
    if match_older:
        return False, 7.0  # Reject posts >= 1 week old

    # 2. ISO / Absolute date parsing
    try:
        dt = datetime.fromisoformat(cleaned.replace('z', '+00:00'))
        age_days = (now_utc - dt.astimezone(timezone.utc)).total_seconds() / 86400.0
        return age_days <= max_days, round(age_days, 2)
    except ValueError:
        pass

    return True, -1.0  # Fallback for unparseable dates
```

---

## 3. Scam Detection & Lead Trust Scoring Engine

Not all LinkedIn posts containing `"hiring"` and `@gmail.com` are genuine job openings. A significant portion are:
* **Course & Training Promos:** *"Python & AI Masterclass! Drop your email below to get 90% discount!"*
* **Engagement Bait:** *"I have 500 AI Engineer interview questions. Comment 'Interested' and drop your email!"*
* **Scam Placement Agencies:** *"Guaranteed job placement! Fee applicable after selection. Contact xyz@gmail.com."*

### Trust Scoring Heuristics (`evaluate_lead_trust`)

Starting Base Score: **70 points**

| Signal | Adjustment | Reason |
|---|---|---|
| **Corporate Email Domain** (`@company.com`, `@techcorp.in`) | **+25 pts** | Verified company email address |
| **Direct Application Phrasing** (*"send resume to"*, *"share CV at"*, *"mail portfolio"*) | **+15 pts** | Clear hiring instruction |
| **Free Webmail Domain** (`@gmail.com`, `@yahoo.com`, `@outlook.com`) | **-15 pts** | Unverified personal email |
| **Comment Bait Phrasing** (*"drop your email"*, *"comment interested"*, *"comment below"*) | **-35 pts** | Engagement farming post |
| **Fee / Course Keywords** (*"placement fee"*, *"registration fee"*, *"masterclass"*, *"enroll"*) | **-40 pts** | Training/course selling |
| **WhatsApp Group Link** (*"chat.whatsapp.com"*, *"join group"*) | **-20 pts** | Low-quality group promo |

#### Score Breakdown & Action Thresholds:
* **Trust Score $\ge 70$:** High Quality Lead $\rightarrow$ Ready for direct automated email outreach.
* **Trust Score $40 - 69$:** Medium Quality Lead $\rightarrow$ Marked `review_needed = True` (included in export with flag).
* **Trust Score $< 40$:** Rejected Lead $\rightarrow$ Filtered out automatically as potential scam/promo.

---

## 4. Dual-Level Deduplication Architecture

```mermaid
graph TD
    In["New Lead Processing"] --> L1{"Level 1 Check<br/>UNIQUE(recruiter_email, post_url)"}
    L1 -- Already Exists --> Skip1["Skip (Duplicate Post)"]
    L1 -- New Pair --> L2{"Level 2 Check<br/>Email Cooldown <= 14 Days"}
    L2 -- In Cooldown --> SaveCool["Save with flag:<br/>in_cooldown = True"]
    L2 -- Fresh Email --> SaveFresh["Save as:<br/>Fresh Qualified Lead"]
```

### Level 1: Composite Post Deduplication (`UNIQUE(recruiter_email, post_url)`)
Prevents recording identical posts when multiple search queries return the same post.

### Level 2: Global Email Cooldown Window (14 Days)
Recruiters frequently repost identical or slightly edited hiring messages every 2-3 days. Without a global cooldown, candidates end up sending duplicate resumes to the same recruiter within a short timeframe.
- If `hr@company.com` was captured 3 days ago, the database saves the new lead but marks `in_cooldown = True`.
- Export tools can easily filter out leads `in_cooldown = True` to preserve recruiter goodwill.
