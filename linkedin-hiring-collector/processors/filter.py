"""
processors/filter.py

All filtering, extraction, and scoring logic.
Takes raw posts from any collector and returns structured, qualified leads.
"""

import re
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional, Tuple

from config import (
    MAX_POST_AGE_DAYS,
    INDIA_ONLY,
    INDIA_KEYWORDS,
    ROLE_KEYWORDS,
    PERSONAL_EMAIL_DOMAINS,
    BLOCKED_EMAILS,
    BLOCKED_EMAIL_DOMAINS,
    BLOCKED_EMAIL_LOCAL_PARTS,
    FOREIGN_GEO_KEYWORDS,
)

try:
    from email_validator import EmailNotValidError, validate_email
except ImportError:  # pragma: no cover - requirements.txt installs it
    EmailNotValidError = ValueError
    validate_email = None

logger = logging.getLogger("LinkedInCollector.Filter")

# Email regex — matches standard email formats
EMAIL_REGEX = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
    re.IGNORECASE
)

# Hiring intent — post must have at least one of these to be a real job post
HIRING_INTENT_WORDS = [
    "hiring", "we are hiring", "urgently hiring", "looking to hire",
    "job opening", "vacancy", "vacancies", "opportunity",
    "send your cv", "send your resume", "send cv", "send resume",
    "apply now", "dm me", "drop your cv", "share your resume",
    "reach out", "interested candidates", "we need", "join our team",
    "open position", "open role", "looking for", "seeking",
]

# News / opinion signals — reject posts that are articles not job posts
NEWS_SIGNALS = [
    "according to", "study shows", "report says", "new research",
    "survey finds", "analysts say", "experts say", "breaking:",
    "update:", "announced today", "press release", "read more at",
]


def is_valid_post_url(url: str) -> bool:
    """
    Reject company channel pages — only accept direct post links.
    Valid:   linkedin.com/posts/author-name_keywords-activity-123456
             linkedin.com/feed/update/urn:li:activity:123456
    Invalid: linkedin.com/company/somecompany/posts/
             linkedin.com/company/somecompany/
    """
    if not url or "linkedin.com" not in url:
        return False
    url_clean = url.split("?")[0].rstrip("/")

    # Reject pure company pages
    if re.search(r"/company/[^/]+/?$", url_clean):
        return False
    if re.search(r"/company/[^/]+/posts/?$", url_clean):
        return False
    if re.search(r"/company/[^/]+/about/?$", url_clean):
        return False

    # Profiles are contacts, not post permalinks.
    if "/in/" in url_clean:
        return False

    has_activity = bool(
        re.search(r"/feed/update/urn:li:activity:\d+", url_clean, re.IGNORECASE)
    )
    has_post_slug = bool(
        re.search(
            r"/posts/[^/?#]*-(?:activity|share|ugcpost)-\d+",
            url_clean,
            re.IGNORECASE,
        )
    )
    return has_activity or has_post_slug


def build_post_key(post: dict, valid_post_url: str, text: str) -> tuple[str, str]:
    """
    Return a stable internal identity even when LinkedIn exposes no permalink.

    The second tuple value is the content fingerprint included in downstream
    records and mail-queue inputs.
    """
    supplied = (post.get("content_fingerprint") or "").strip().lower()
    if re.fullmatch(r"[a-f0-9]{64}", supplied):
        fingerprint = supplied
    else:
        normalized_text = " ".join((text or "").split()).strip()
        author_identity = (
            post.get("author_profile_url")
            or post.get("author_name")
            or ""
        ).strip()
        fingerprint = hashlib.sha256(
            f"{author_identity}\n{normalized_text}".encode("utf-8")
        ).hexdigest()

    return f"linkedin-content:{fingerprint}", fingerprint


def has_hiring_intent(text: str) -> tuple[bool, bool]:
    """Returns (has_intent, is_news)."""
    text_lower = text.lower()

    # Must have at least one hiring intent signal
    has_intent = any(word in text_lower for word in HIRING_INTENT_WORDS)

    # Must NOT be a news article masquerading as a post
    is_news = any(signal in text_lower for signal in NEWS_SIGNALS)

    return has_intent, is_news


def extract_emails(text: str) -> list[str]:
    """Extract unique, syntactically validated, non-placeholder emails."""
    found = EMAIL_REGEX.findall(text)
    emails = []
    seen = set()
    for email in found:
        email = email.lower().strip().rstrip(".,;:()")
        if email in BLOCKED_EMAILS:
            continue
        if email.endswith((".png", ".jpg", ".gif", ".svg", ".jpeg", ".pdf", ".mp4", ".webp")):
            continue
        local_part, _, domain = email.partition("@")
        if (
            not local_part
            or domain in BLOCKED_EMAIL_DOMAINS
            or local_part in BLOCKED_EMAIL_LOCAL_PARTS
        ):
            continue
        if validate_email is not None:
            try:
                email = validate_email(
                    email,
                    check_deliverability=False,
                ).normalized.lower()
            except EmailNotValidError:
                continue
        elif len(email) < 6 or "." not in domain:
            continue
        if email in seen:
            continue
        seen.add(email)
        emails.append(email)
    return emails


def check_date_filter(age_days: int, posted_date: str) -> tuple[bool, int]:
    """Returns (is_valid, age_days)."""
    if age_days >= 0:
        return age_days <= MAX_POST_AGE_DAYS, age_days

    if posted_date and posted_date not in ("unknown", "recent"):
        try:
            dt = datetime.fromisoformat(posted_date.replace("Z", "+00:00"))
            computed_days = (datetime.now(timezone.utc) - dt).days
            return computed_days <= MAX_POST_AGE_DAYS, computed_days
        except Exception:
            pass

    # Age unknown — allow through with flag
    return True, -1


def check_role_match(text: str) -> bool:
    """Returns True if post mentions at least one target role/technology."""
    text_lower = text.lower()
    return any(keyword in text_lower for keyword in ROLE_KEYWORDS)


def check_india_match(text: str, author: str) -> bool:
    """Returns True if post is India-relevant."""
    if not INDIA_ONLY:
        return True
    combined = (text + " " + author).lower()
    if any(
        re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", combined)
        for keyword in FOREIGN_GEO_KEYWORDS
    ):
        return False
    return any(
        re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", combined)
        for keyword in INDIA_KEYWORDS
    )


def is_candidate_open_to_work(text: str) -> bool:
    """Reject candidate self-promotion rather than employer hiring outreach."""
    normalized = " ".join((text or "").lower().split())
    direct_patterns = [
        r"\bopen\s+to\s+work\b",
        r"#\s*opentowork\b",
        r"\bactively\s+(?:looking|seeking)\s+for\s+(?:a\s+)?(?:job|role|opportunit)",
        r"\bseeking\s+(?:my\s+)?next\s+(?:role|opportunit)",
        r"\bavailable\s+for\s+immediate\s+join",
    ]
    if any(re.search(pattern, normalized) for pattern in direct_patterns):
        return True
    return (
        bool(re.search(r"#\s*immediatejoiner\b", normalized))
        and any(
            first_person in normalized
            for first_person in ("i am", "i'm", "my profile", "my experience")
        )
    )


def compute_trust_score(
    emails: list[str], text: str, is_india: bool, age_days: int
) -> tuple[int, bool, list[str]]:
    """
    Compute a 0–100 trust score.

    KEY RULE: Gmail / personal email domains do NOT reduce the score.
    They only set review_needed = True.
    Legitimate senior professionals (PwC, EY, Infosys) regularly use gmail for hiring.
    """
    score = 65  # Baseline
    flags = []
    review_needed = False

    # Corporate email domain → bonus
    has_corporate = any(
        email.split("@")[1] not in PERSONAL_EMAIL_DOMAINS
        for email in emails
    )
    if has_corporate:
        score += 20  # Corporate email bonus

    # Personal email domain → review flag only, no score penalty
    all_personal = all(
        email.split("@")[1] in PERSONAL_EMAIL_DOMAINS
        for email in emails
    )
    if all_personal:
        flags.append("personal_email_only")
        review_needed = True
        # NO SCORE PENALTY — gmail is common among legitimate recruiters

    # Freshness bonus
    if 0 <= age_days <= 1:
        score += 10
    elif 2 <= age_days <= 4:
        score += 5

    # India bonus
    if is_india:
        score += 5

    # Scam signals — these DO reduce the score (real red flags)
    scam_patterns = [
        (r"\bprocess fee\b", "process_fee_mentioned"),
        (r"\bregistration fee\b", "registration_fee_mentioned"),
        (r"\b(earn|make)\s+\d+[k ]?\s*per\s+(day|week)\b", "unrealistic_earnings"),
        (r"\bmulti.?level\b|\bmlm\b|\bdownline\b", "mlm_signal"),
        (r"\bwork from home\b.{0,50}\blakh\b", "wfh_lakh_combo"),
    ]
    for pattern, flag_name in scam_patterns:
        if re.search(pattern, text, re.IGNORECASE):
            score -= 25
            flags.append(flag_name)
            review_needed = True

    return max(0, min(100, score)), review_needed, flags


def process_post(post: dict, index: int) -> Tuple[Optional[dict], Optional[str]]:
    """
    Full processing pipeline for a single raw post.
    Returns (qualified_lead_dict, None) or (None, rejection_reason).
    """
    text = post.get("full_post") or post.get("text", "")
    candidate_url = (post.get("post_url") or "").split("?")[0].strip()
    url = candidate_url if is_valid_post_url(candidate_url) else ""
    post_key, fingerprint = build_post_key(post, url, text)

    # LinkedIn's current content-search cards often omit a permalink. Full post
    # content plus its stable fingerprint is sufficient for mail preparation.
    if not text.strip():
        logger.debug("SKIP (empty post content)")
        return None, "empty post content"

    age_days    = post.get("age_days", -1)
    posted_date = post.get("posted_date", "unknown")
    author_name = post.get("author_name", "LinkedIn Recruiter")
    author_role = post.get("author_role", "Hiring Contact")
    source      = post.get("source", "unknown")

    # ── Filter 2: Minimum post length ─────────────────────────────────────────
    if len(text) < 80:
        logger.debug(f"SKIP (too short, {len(text)} chars): {url}")
        return None, "too short"

    # ── Filter 3: Candidate self-promotion ────────────────────────────────────
    if is_candidate_open_to_work(text):
        logger.debug("SKIP (candidate open-to-work post): %s", post_key)
        return None, "candidate open to work"

    # ── Filter 4: Hiring intent check ─────────────────────────────────────────
    has_intent, is_news = has_hiring_intent(text)
    if is_news and len(text) < 800:
        logger.debug(f"SKIP (news article masquerading as post): {url}")
        return None, "news article"

    # ── Filter 5: Date ────────────────────────────────────────────────────────
    is_fresh, age_days = check_date_filter(age_days, posted_date)
    if not is_fresh:
        logger.debug(f"SKIP (too old, {age_days}d): {url}")
        return None, f"too old ({age_days}d)"

    # ── Filter 6: Role match ──────────────────────────────────────────────────
    if not check_role_match(text):
        logger.debug(f"SKIP (no role match): {url}")
        return None, "no role match"

    # ── Filter 7: Extract and validate emails ─────────────────────────────────
    emails = extract_emails(text)
    if not emails:
        logger.debug(f"SKIP (no email found): {url}")
        return None, "no email found"

    # ── Filter 8: India geo ───────────────────────────────────────────────────
    is_india = check_india_match(text, author_name)
    if INDIA_ONLY and not is_india:
        logger.debug(f"SKIP (not India): {url}")
        return None, "not India"

    # ── Scoring ───────────────────────────────────────────────────────────────
    trust_score, review_needed, scam_flags = compute_trust_score(
        emails, text, is_india, age_days
    )
    
    # If no explicit hiring intent words were found, but it has an email and role match,
    # we keep it but flag it for review with a lower score.
    if not has_intent:
        trust_score -= 20
        review_needed = True
        scam_flags.append("no_explicit_hiring_words")

    # Detect primary job role
    text_lower = text.lower()
    job_role = "AI/ML Role"
    role_priority = [
        ("genai", "GenAI Engineer"), ("llm", "LLM Engineer"),
        ("langchain", "LLM/LangChain"), ("mlops", "MLOps Engineer"),
        ("machine learning", "ML Engineer"), ("data scientist", "Data Scientist"),
        ("ai engineer", "AI Engineer"), ("python developer", "Python Developer"),
        ("python engineer", "Python Engineer"), ("nlp", "NLP Engineer"),
        ("deep learning", "Deep Learning Engineer"), ("data engineer", "Data Engineer"),
    ]
    for kw, label in role_priority:
        if kw in text_lower:
            job_role = label
            break

    primary_email = emails[0]

    return {
        "id":                 index,
        "recruiter_email":    primary_email,
        "all_emails":         emails,
        "recruiter_name":     author_name,
        "recruiter_role":     author_role,
        "job_role":           job_role,
        "post_url":           url,
        "post_key":           post_key,
        "content_fingerprint": fingerprint,
        "full_post":          text,
        "post_snippet":       text[:300] + "..." if len(text) > 300 else text,
        "is_india":           is_india,
        "post_age_days":      age_days,
        "posted_date":        posted_date,
        "is_corporate_email": any(
            e.split("@")[1] not in PERSONAL_EMAIL_DOMAINS for e in emails
        ),
        "trust_score":        trust_score,
        "review_needed":      review_needed,
        "scam_flags":         scam_flags,
        "source":             source,
        "collected_at":       datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, None
