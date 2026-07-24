"""
main.py — LinkedIn Hiring Post Collector
Orchestrates all collectors, filters, deduplicates, and saves results.

Usage:
    python main.py                   # Run all configured collectors
    python main.py --source voyager  # Voyager API only
    python main.py --source apify    # Apify cloud only
    python main.py --source local    # Playwright local scraper (100% free)
    python main.py --dry-run         # Process but don't save to DB
"""

import argparse
import csv
import json
import sys
import logging
from pathlib import Path

from config import (
    setup_logging,
    SEARCH_QUERIES,
    OUTPUT_JSON_PATH,
    OUTPUT_CSV_PATH,
    SAVE_FULL_POST,
)
from collectors.voyager_collector import VoyagerCollector
from collectors.apify_collector   import ApifyCollector
try:
    from collectors.playwright_collector import PlaywrightCollector
except ImportError:
    PlaywrightCollector = None
from processors.filter            import process_post
from processors.dedup             import DedupDatabase


def save_outputs(leads: list[dict]):
    """Save qualified leads to JSON and CSV."""
    # JSON
    with open(OUTPUT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(leads, f, indent=2, ensure_ascii=False)

    # CSV — flatten for email tool import
    if leads:
        csv_fields = [
            "id", "recruiter_email", "recruiter_name", "recruiter_role",
            "job_role", "post_url", "post_snippet", "is_india", "post_age_days",
            "posted_date", "is_corporate_email", "trust_score", "review_needed",
            "scam_flags", "source", "collected_at",
        ]
        if SAVE_FULL_POST:
            csv_fields.append("full_post")

        with open(OUTPUT_CSV_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
            writer.writeheader()
            for lead in leads:
                row = dict(lead)
                row["scam_flags"] = "; ".join(lead.get("scam_flags", []))
                writer.writerow(row)


def run(source: str = "all", dry_run: bool = False):
    logger = setup_logging()

    logger.info("=" * 60)
    logger.info("  🚀 LinkedIn Hiring Post Collector")
    logger.info("=" * 60)

    raw_posts = []
    sources_used = []

    # ── Collect ────────────────────────────────────────────────────────────────
    if source in ("all", "apify"):
        apify = ApifyCollector()
        posts = apify.collect(SEARCH_QUERIES)
        if posts:
            raw_posts.extend(posts)
            sources_used.append(f"apify ({len(posts)} raw)")

    if source in ("all", "voyager"):
        voyager = VoyagerCollector()
        posts = voyager.collect(SEARCH_QUERIES)
        if posts:
            raw_posts.extend(posts)
            sources_used.append(f"voyager ({len(posts)} raw)")
            
    if source in ("all", "local"):
        if PlaywrightCollector:
            playwright = PlaywrightCollector()
            posts = playwright.collect()
            if posts:
                raw_posts.extend(posts)
                sources_used.append(f"local ({len(posts)} raw)")
        else:
            logger.error("PlaywrightCollector could not be loaded. Please run setup_playwright.py first.")

    if not raw_posts:
        logger.warning("No posts collected. Check your credentials in .env!")
        logger.warning("  → For Voyager: add LI_AT_COOKIE + JSESSIONID to .env")
        logger.warning("  → For Apify:   add APIFY_API_TOKEN to .env (free at apify.com)")
        _print_summary(0, 0, 0, 0, 0, 0, sources_used)
        return

    logger.info(f"Total raw posts collected: {len(raw_posts)}")
    logger.info("Processing and filtering...")

    # ── Process + Dedup ───────────────────────────────────────────────────────
    db = DedupDatabase()
    qualified_leads = []

    stats = {
        "scanned": len(raw_posts),
        "qualified": 0,
        "duplicates": 0,
        "cooldown": 0,
        "filtered_out": 0,
    }

    for idx, post in enumerate(raw_posts, 1):
        lead = process_post(post, idx)
        if not lead:
            stats["filtered_out"] += 1
            continue

        # Dedup check per email in post
        is_dup, in_cooldown = db.is_duplicate(lead["post_url"], lead["recruiter_email"])
        if is_dup:
            stats["duplicates"] += 1
            continue
        if in_cooldown:
            stats["cooldown"] += 1
            lead["in_cooldown"] = True
        else:
            lead["in_cooldown"] = False

        qualified_leads.append(lead)
        stats["qualified"] += 1

        if not dry_run:
            db.save(lead)

        logger.info(
            f"  ✅ Lead #{stats['qualified']}: {lead['recruiter_email']} "
            f"(by {lead['recruiter_name']}, {lead['post_age_days']}d old, "
            f"score={lead['trust_score']})"
        )

    # ── Save outputs ──────────────────────────────────────────────────────────
    if qualified_leads and not dry_run:
        save_outputs(qualified_leads)
        logger.info(f"Saved {len(qualified_leads)} leads to:")
        logger.info(f"  → {OUTPUT_JSON_PATH}")
        logger.info(f"  → {OUTPUT_CSV_PATH}")

    _print_summary(
        stats["scanned"],
        stats["qualified"],
        stats["duplicates"],
        stats["cooldown"],
        stats["filtered_out"],
        db.get_total_count(),
        sources_used,
    )


def _print_summary(scanned, qualified, duplicates, cooldown, filtered, total_db, sources):
    logger = logging.getLogger("LinkedInCollector")
    logger.info("")
    logger.info("=" * 60)
    logger.info("  📊 COLLECTION RUN SUMMARY")
    logger.info("=" * 60)
    logger.info(f"  • Sources Used           : {', '.join(sources) if sources else 'none'}")
    logger.info(f"  • Total Posts Scanned    : {scanned}")
    logger.info(f"  • Filtered Out           : {filtered}  (no email / wrong role / too old / not India)")
    logger.info(f"  • Duplicate Posts Skipped: {duplicates}")
    logger.info(f"  • Leads in Cooldown      : {cooldown}")
    logger.info(f"  • Fresh Qualified Leads  : {qualified}")
    logger.info(f"  • Total Leads in DB      : {total_db}")
    logger.info("=" * 60)
    if qualified == 0:
        logger.info("")
        logger.info("  ⚠️  No leads found. Checklist:")
        logger.info("     1. Add JSESSIONID to .env (for Voyager API)")
        logger.info("     2. Sign up at apify.com and add APIFY_API_TOKEN to .env")
        logger.info("     3. Refresh LI_AT_COOKIE — it may have expired")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="LinkedIn Hiring Post Collector")
    parser.add_argument(
        "--source",
        choices=["all", "voyager", "apify", "local"],
        default="all",
        help="Which collector(s) to run (default: all)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Process posts but don't save to database",
    )
    args = parser.parse_args()
    run(source=args.source, dry_run=args.dry_run)
