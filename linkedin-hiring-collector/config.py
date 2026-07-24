"""
config.py — All settings, search queries, and filter parameters.
Edit this file to customize your collection behaviour.
"""

import os
import logging
from pathlib import Path
from dotenv import load_dotenv

# ── Load .env ─────────────────────────────────────────────────────────────────
load_dotenv()

# ── Credentials ───────────────────────────────────────────────────────────────
LI_AT_COOKIE   = os.getenv("LI_AT_COOKIE", "")
JSESSIONID     = os.getenv("JSESSIONID", "")
APIFY_API_TOKEN = os.getenv("APIFY_API_TOKEN", "")

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).parent
STORAGE_DIR = BASE_DIR / "storage"
OUTPUT_DIR  = BASE_DIR / "output"
LOGS_DIR    = BASE_DIR / "logs"

for d in [STORAGE_DIR, OUTPUT_DIR, LOGS_DIR]:
    d.mkdir(exist_ok=True)

DB_PATH          = STORAGE_DIR / "leads.db"
OUTPUT_JSON_PATH = OUTPUT_DIR  / "qualified_leads.json"
OUTPUT_CSV_PATH  = OUTPUT_DIR  / "qualified_leads.csv"
LOG_PATH         = LOGS_DIR    / "collector.log"

# ── Core Filter Settings ───────────────────────────────────────────────────────
MAX_POST_AGE_DAYS = 7          # Only accept posts ≤ 7 days old
INDIA_ONLY        = True       # Set False for global leads
SAVE_FULL_POST    = True       # Save full post text in output

# ── Search Queries ─────────────────────────────────────────────────────────────
# These are used by BOTH the Voyager API and Apify collector.
# Keep them natural-language (not boolean AND) for Apify; Voyager handles raw keywords.
SEARCH_QUERIES = [
    '"Hiring" AND "Forward Deployed Engineer" AND "India"',
    '"Hiring" AND "RAG Engineer" AND "India"',
    '"Hiring" AND ("GenAI" OR "LLM") AND "resume"',
    '"Looking for" AND "AI Engineer" AND "gmail.com"',
    '"Hiring" AND "Machine Learning" AND "apply"',
    '"We are hiring" AND "AI Engineer" AND "India"',
    '"Hiring" AND "NLP Engineer" AND "India"',
    '"Hiring" AND ("Data Scientist" OR "Machine Learning") AND "India" AND "gmail.com"',
    '"Urgently hiring" AND "Python developer" AND "India"',
    '"Hiring" AND ("Agentic AI" OR "AI Agents") AND "India"',
]

# ── Role Keywords (post must match at least one) ───────────────────────────────
ROLE_KEYWORDS = [
    "ai engineer", "artificial intelligence", "machine learning", "ml engineer",
    "data scientist", "python developer", "python engineer", "genai", "llm",
    "large language model", "nlp", "deep learning", "data engineer",
    "forward deployed", "gen ai", "generative ai", "mlops",
    "rag engineer", "agentic ai", "ai agent", "prompt engineer",
]

# ── India Geo Keywords ─────────────────────────────────────────────────────────
INDIA_KEYWORDS = [
    "india", "bangalore", "bengaluru", "hyderabad", "pune", "gurgaon", "gurugram",
    "noida", "delhi", "ncr", "mumbai", "chennai", "kolkata", "ahmedabad",
    "remote india", "pan india", "work from india",
]

# ── Scam / Spam Signals (email from these domains → mark review_needed = True) ─
PERSONAL_EMAIL_DOMAINS = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "rediffmail.com"}

# ── Blocked Emails (always skip) ──────────────────────────────────────────────
BLOCKED_EMAILS = {
    "noreply@linkedin.com", "jobs@linkedin.com", "support@linkedin.com",
}

# ── Apify Settings ────────────────────────────────────────────────────────────
# Confirmed working actor: 3.5M runs, 4.94/5 rating, $0.20/run for ~10 posts
APIFY_ACTOR_ID    = "harvestapi/linkedin-post-search"
APIFY_MAX_RESULTS = 50    # per query (within free $5/mo budget)

# ── Voyager API Settings ──────────────────────────────────────────────────────
VOYAGER_MAX_RESULTS    = 50    # per query
VOYAGER_RATE_LIMIT_SEC = 6.0  # seconds between requests (be polite)


def setup_logging() -> logging.Logger:
    """Configure structured logging to console and rotating log file."""
    fmt  = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    dfmt = "%Y-%m-%d %H:%M:%S"

    logger = logging.getLogger("LinkedInCollector")
    logger.setLevel(logging.DEBUG)

    if logger.handlers:
        return logger

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(fmt, dfmt))
    logger.addHandler(ch)

    # File handler
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(fmt, dfmt))
    logger.addHandler(fh)

    return logger
