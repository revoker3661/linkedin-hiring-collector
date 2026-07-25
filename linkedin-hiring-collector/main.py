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
    OUTPUT_DIR,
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


def save_outputs(leads: list[dict], rejected: list[dict], suffix: str):
    """Save qualified leads and rejected posts to JSON/CSV."""
    json_path = OUTPUT_DIR / f"qualified_leads{suffix}.json"
    csv_path  = OUTPUT_DIR / f"qualified_leads{suffix}.csv"
    rejected_path = OUTPUT_DIR / f"rejected_posts{suffix}.json"

    # JSON
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(leads, f, indent=2, ensure_ascii=False)

    # Rejected JSON
    with open(rejected_path, "w", encoding="utf-8") as f:
        json.dump(rejected, f, indent=2, ensure_ascii=False)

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

        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
            writer.writeheader()
            for lead in leads:
                row = dict(lead)
                row["scam_flags"] = "; ".join(lead.get("scam_flags", []))
                writer.writerow(row)
    return json_path, csv_path, rejected_path


def execute_collection_run(source: str, dry_run: bool, timeframe: str, suffix: str):
    logger = logging.getLogger("LinkedInCollector")

    logger.info("=" * 60)
    logger.info(f"  🚀 LinkedIn Hiring Post Collector - Phase: {timeframe}")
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
            playwright = PlaywrightCollector(max_scrolls=750, timeframe=timeframe)
            posts = playwright.collect()
            if posts:
                raw_posts.extend(posts)
                sources_used.append(f"local ({len(posts)} raw)")
        else:
            logger.error("PlaywrightCollector could not be loaded. Please run setup_playwright.py first.")

    if not raw_posts:
        logger.warning(f"No posts collected in phase {timeframe}.")
        _print_summary(0, 0, 0, 0, 0, 0, sources_used, suffix)
        return

    logger.info(f"Total raw posts collected: {len(raw_posts)}")
    logger.info("Processing and filtering...")

    # ── Process + Dedup ───────────────────────────────────────────────────────
    db = DedupDatabase()
    qualified_leads = []
    rejected_posts = []

    stats = {
        "scanned": len(raw_posts),
        "qualified": 0,
        "duplicates": 0,
        "cooldown": 0,
        "filtered_out": 0,
    }

    for idx, post in enumerate(raw_posts, 1):
        lead, rejection_reason = process_post(post, idx)
        if not lead:
            post["rejection_reason"] = rejection_reason
            rejected_posts.append(post)
            stats["filtered_out"] += 1
            continue

        # Dedup check per email in post
        is_dup, in_cooldown = db.is_duplicate(lead["post_url"], lead["recruiter_email"])
        if is_dup:
            logger.info(f"  ⏭️ Duplicate Skipped: {lead['recruiter_email']} for post {lead['post_url']}")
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
    if not dry_run:
        jp, cp, rp = save_outputs(qualified_leads, rejected_posts, suffix)
        logger.info(f"Saved {len(qualified_leads)} leads and {len(rejected_posts)} rejected posts to:")
        logger.info(f"  → {jp}")
        logger.info(f"  → {cp}")
        logger.info(f"  → {rp}")

    _print_summary(
        stats["scanned"],
        stats["qualified"],
        stats["duplicates"],
        stats["cooldown"],
        stats["filtered_out"],
        db.get_total_count(),
        sources_used,
        suffix,
    )


def run(source: str = "all", dry_run: bool = False):
    setup_logging()
    
    # Phase 1: Last 24 Hours
    execute_collection_run(source, dry_run, timeframe="past-24h", suffix="_24h")
    
    # Phase 2: Past Week (7 days)
    execute_collection_run(source, dry_run, timeframe="past-week", suffix="_7d")


def _print_summary(scanned, qualified, duplicates, cooldown, filtered, total_db, sources, suffix):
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
