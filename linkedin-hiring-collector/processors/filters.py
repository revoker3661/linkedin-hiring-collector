"""
Filtering Suite: Post Age Filter (Max 4 Days), India Geo-Filter & Role Keyword Matcher.
"""

import re
import logging
from datetime import datetime, timezone, timedelta
from typing import Tuple, List, Optional
from config import INDIA_LOCATIONS, TARGET_ROLES, MAX_POST_AGE_DAYS

logger = logging.getLogger("LinkedInCollector.Filters")

def parse_and_filter_post_age(posted_date: str, max_days: float = MAX_POST_AGE_DAYS) -> Tuple[bool, float]:
    """
    Parses various post date formats and validates if post age <= max_days.
    Returns (is_valid_under_max_days, exact_age_in_days).
    If date unparseable, returns (True, -1.0) to retain post with date_unknown flag.
    """
    if not posted_date or not isinstance(posted_date, str):
        return True, -1.0

    cleaned = posted_date.strip().lower()
    now_utc = datetime.now(timezone.utc)

    # 1. Check relative minutes / hours
    match_h = re.search(r'(\d+)\s*(m|min|minute|h|hr|hour)s?\s*ago', cleaned)
    if match_h:
        val = float(match_h.group(1))
        unit = match_h.group(2)
        age_days = (val / 24.0) if 'h' in unit else (val / (24.0 * 60))
        return age_days <= max_days, round(age_days, 2)

    # 2. Check relative days
    match_d = re.search(r'(\d+)\s*(d|day)s?\s*ago', cleaned)
    if match_d:
        age_days = float(match_d.group(1))
        return age_days <= max_days, age_days

    # 3. Check older relative units (weeks, months, years) -> Reject immediately
    match_older = re.search(r'(\d+)\s*(w|wk|week|mo|month|y|yr|year)s?\s*ago', cleaned)
    if match_older:
        return False, 7.0

    # 4. Parse ISO or absolute timestamps
    try:
        dt = datetime.fromisoformat(cleaned.replace('z', '+00:00'))
        age_days = (now_utc - dt.astimezone(timezone.utc)).total_seconds() / 86400.0
        return age_days <= max_days, round(age_days, 2)
    except (ValueError, TypeError):
        pass

    # 5. Check unix epoch timestamp
    if cleaned.isdigit():
        try:
            ts = float(cleaned)
            if ts > 1e11:  # Milliseconds
                ts /= 1000.0
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            age_days = (now_utc - dt).total_seconds() / 86400.0
            return age_days <= max_days, round(age_days, 2)
        except Exception:
            pass

    # Unparseable -> Default retain with age = -1.0
    return True, -1.0

def check_india_location(text: str, author_location: str = "", location_keywords: List[str] = INDIA_LOCATIONS) -> bool:
    """
    Checks if post text or author location matches Indian geography keywords.
    Returns True if an Indian keyword is matched.
    """
    combined = f"{text or ''} {author_location or ''}".lower()

    for kw in location_keywords:
        # Word boundary match to prevent partial string matches
        pattern = r'\b' + re.escape(kw.lower()) + r'\b'
        if re.search(pattern, combined):
            return True

    return False

def match_job_role(text: str, target_roles: List[str] = TARGET_ROLES) -> str:
    """
    Matches post text against target role keywords.
    Returns the first matching role string, or a fallback role string.
    """
    if not text:
        return "Python / AI Engineer"

    text_lower = text.lower()

    for role in target_roles:
        pattern = r'\b' + re.escape(role.lower()) + r'\b'
        if re.search(pattern, text_lower):
            return role

    return "Python / AI Engineer"
