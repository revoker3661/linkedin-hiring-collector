"""
Lead Trust & Scam Detection Engine.
Calculates a Trust Score (0-100) for every hiring lead based on post phrasing,
email domain type, comment-farming signals, and fee/course promotion keywords.
"""

import re
from typing import Tuple, List

# Phrasing Keyword Signals
DIRECT_APPLY_PATTERNS = [
    r"send\s+(your\s+)?(resume|cv)",
    r"share\s+(your\s+)?(resume|cv|profile)",
    r"mail\s+(your\s+)?(resume|cv)",
    r"email\s+(your\s+)?(resume|cv)",
    r"apply\s+at",
    r"forward\s+(your\s+)?(resume|cv)"
]

COMMENT_BAIT_PATTERNS = [
    r"drop\s+your\s+email",
    r"comment\s+interested",
    r"comment\s+below",
    r"drop\s+your\s+resume\s+in\s+comment",
    r"type\s+yes",
    r"interested\s+candidates\s+comment"
]

COURSE_PROMO_PATTERNS = [
    r"placement\s+fee",
    r"registration\s+fee",
    r"masterclass",
    r"free\s+webinar",
    r"enroll\s+now",
    r"guaranteed\s+job",
    r"paid\s+course",
    r"bootcamp"
]

WHATSAPP_PATTERNS = [
    r"chat\.whatsapp\.com",
    r"join\s+whatsapp\s+group",
    r"whatsapp\s+us"
]

def evaluate_lead_trust(text: str, email: str, is_corporate: bool) -> Tuple[int, bool, List[str]]:
    """
    Evaluates post text and email domain quality.
    Returns:
        - trust_score: Integer from 0 to 100
        - review_needed: True if score < 60 or free webmail
        - scam_flags: List of detected warning flags
    """
    score = 70
    flags = []
    text_lower = text.lower() if text else ""

    # Signal 1: Corporate vs. Free Email Domain
    if is_corporate:
        score += 25
    else:
        score -= 15
        flags.append("free_webmail_domain")

    # Signal 2: Direct Application Phrasing
    if any(re.search(pat, text_lower) for pat in DIRECT_APPLY_PATTERNS):
        score += 15
    
    # Signal 3: Comment Farming / Engagement Bait
    if any(re.search(pat, text_lower) for pat in COMMENT_BAIT_PATTERNS):
        score -= 35
        flags.append("comment_bait")

    # Signal 4: Course / Fee Promotion
    if any(re.search(pat, text_lower) for pat in COURSE_PROMO_PATTERNS):
        score -= 40
        flags.append("course_or_fee_promo")

    # Signal 5: WhatsApp Group Links
    if any(re.search(pat, text_lower) for pat in WHATSAPP_PATTERNS):
        score -= 20
        flags.append("whatsapp_group_promo")

    # Clamp score to [0, 100]
    score = max(0, min(100, score))
    review_needed = (score < 60) or (not is_corporate)

    return score, review_needed, flags
