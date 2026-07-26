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
import re
import time
from datetime import datetime
from pathlib import Path

from config import (
    setup_logging,
    SEARCH_QUERIES,
    OUTPUT_DIR,
    SAVE_FULL_POST,
    PLAYWRIGHT_TARGET_POSTS_24H,
    PLAYWRIGHT_TARGET_POSTS_7D,
)
from collectors.voyager_collector import VoyagerCollector
from collectors.apify_collector   import ApifyCollector
try:
    from collectors.playwright_collector import PlaywrightCollector
except ImportError:
    PlaywrightCollector = None
from processors.filter            import process_post
from processors.dedup             import DedupDatabase


def _replace_with_retry(
    temporary_path: Path,
    destination: Path,
    attempts: int = 8,
) -> None:
    """Handle brief Windows/antivirus locks around atomic replacements."""
    for attempt in range(1, attempts + 1):
        try:
            temporary_path.replace(destination)
            return
        except PermissionError:
            if attempt >= attempts:
                raise
            time.sleep(0.1 * attempt)


def _atomic_json(path: Path, payload) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _replace_with_retry(temporary_path, path)


def create_run_directory(base_output_dir: Path | None = None) -> Path:
    """Create one collision-safe timestamped directory for the whole run."""
    runs_dir = Path(base_output_dir or OUTPUT_DIR) / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    candidate = runs_dir / timestamp
    suffix = 2
    while candidate.exists():
        candidate = runs_dir / f"{timestamp}_{suffix:02d}"
        suffix += 1
    candidate.mkdir()
    return candidate


def _atomic_csv(
    path: Path,
    rows: list[dict],
    fields: list[str],
) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with open(
        temporary_path,
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=fields,
            extrasaction="ignore",
        )
        writer.writeheader()
        for item in rows:
            row = dict(item)
            for field in ("all_emails", "all_recipient_emails", "scam_flags"):
                if isinstance(row.get(field), list):
                    row[field] = "; ".join(row[field])
            writer.writerow(row)
    _replace_with_retry(temporary_path, path)


def _mail_queue_record(lead: dict) -> dict:
    return {
        "queue_id": f"{lead['post_key']}|{lead['recruiter_email']}",
        "mail_status": (
            "cooldown" if lead.get("in_cooldown") else "pending"
        ),
        "recipient_email": lead["recruiter_email"],
        "all_recipient_emails": lead.get("all_emails", []),
        "recipient_name": lead.get("recruiter_name", ""),
        "recipient_role": lead.get("recruiter_role", ""),
        "job_role": lead.get("job_role", ""),
        "full_post": lead.get("full_post", ""),
        "post_key": lead["post_key"],
        "content_fingerprint": lead["content_fingerprint"],
        "post_url": lead.get("post_url") or None,
        "post_age_days": lead.get("post_age_days", -1),
        "trust_score": lead.get("trust_score", 0),
        "review_needed": lead.get("review_needed", False),
        "scam_flags": lead.get("scam_flags", []),
        "source": lead.get("source", ""),
        "collected_at": lead.get("collected_at", ""),
    }


def save_outputs(
    leads: list[dict],
    rejected: list[dict],
    suffix: str,
    output_dir: Path | None = None,
):
    """Atomically save qualified, rejected, and mail-system artifacts."""
    target_dir = Path(output_dir or OUTPUT_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)
    json_path = target_dir / f"qualified_leads{suffix}.json"
    csv_path  = target_dir / f"qualified_leads{suffix}.csv"
    rejected_path = target_dir / f"rejected_posts{suffix}.json"
    rejected_csv_path = target_dir / f"rejected_posts{suffix}.csv"
    mail_json_path = target_dir / f"mail_queue{suffix}.json"
    mail_jsonl_path = target_dir / f"mail_queue{suffix}.jsonl"
    mail_csv_path = target_dir / f"mail_queue{suffix}.csv"

    _atomic_json(json_path, leads)
    _atomic_json(rejected_path, rejected)

    qualified_fields = [
        "id", "post_key", "content_fingerprint", "recruiter_email",
        "all_emails", "recruiter_name", "recruiter_role", "job_role",
        "post_url", "post_snippet", "is_india", "post_age_days",
        "posted_date", "is_corporate_email", "trust_score",
        "review_needed", "in_cooldown", "scam_flags", "source",
        "collected_at",
    ]
    if SAVE_FULL_POST:
        qualified_fields.append("full_post")
    _atomic_csv(csv_path, leads, qualified_fields)
    rejected_fields = [
        "content_fingerprint", "full_post", "author_name", "author_role",
        "author_profile_url", "post_url", "age_days", "posted_date",
        "source", "search_query", "rejection_reason",
    ]
    _atomic_csv(rejected_csv_path, rejected, rejected_fields)

    mail_records = [_mail_queue_record(lead) for lead in leads]
    mail_fields = [
        "queue_id", "mail_status", "recipient_email",
        "all_recipient_emails", "recipient_name", "recipient_role",
        "job_role", "full_post", "post_key", "content_fingerprint",
        "post_url", "post_age_days", "trust_score", "review_needed",
        "scam_flags", "source", "collected_at",
    ]
    _atomic_json(mail_json_path, mail_records)
    _atomic_csv(mail_csv_path, mail_records, mail_fields)

    temporary_jsonl = mail_jsonl_path.with_suffix(
        mail_jsonl_path.suffix + ".tmp"
    )
    with open(temporary_jsonl, "w", encoding="utf-8") as queue_file:
        for record in mail_records:
            queue_file.write(json.dumps(record, ensure_ascii=False) + "\n")
    _replace_with_retry(temporary_jsonl, mail_jsonl_path)

    return (
        json_path,
        csv_path,
        rejected_path,
        rejected_csv_path,
        mail_json_path,
        mail_jsonl_path,
        mail_csv_path,
    )


def execute_collection_run(
    source: str,
    dry_run: bool,
    timeframe: str,
    suffix: str,
    queries: list[str],
    run_seen: set[str],
    *,
    run_dir: Path | None = None,
    run_id: str = "",
    db: DedupDatabase | None = None,
) -> dict:
    logger = logging.getLogger("LinkedInCollector")
    target_dir = Path(run_dir or OUTPUT_DIR)
    run_id = run_id or target_dir.name
    db = db or DedupDatabase()

    logger.info("=" * 60)
    logger.info(f"  🚀 LinkedIn Hiring Post Collector - Phase: {timeframe}")
    logger.info("=" * 60)

    raw_posts = []
    sources_used = []
    query_results = []
    collection_report_path = ""

    # ── Collect ────────────────────────────────────────────────────────────────
    if source in ("all", "apify"):
        apify = ApifyCollector()
        posts = apify.collect(queries)
        if posts:
            raw_posts.extend(posts)
            sources_used.append(f"apify ({len(posts)} raw)")

    if source in ("all", "voyager"):
        voyager = VoyagerCollector()
        posts = voyager.collect(queries)
        if posts:
            raw_posts.extend(posts)
            sources_used.append(f"voyager ({len(posts)} raw)")
            
    if source in ("all", "local"):
        if PlaywrightCollector:
            target_posts = (
                PLAYWRIGHT_TARGET_POSTS_24H
                if timeframe == "past-24h"
                else PLAYWRIGHT_TARGET_POSTS_7D
            )
            playwright = PlaywrightCollector(
                timeframe=timeframe,
                target_posts=target_posts,
                output_dir=target_dir,
            )
            posts = playwright.collect(queries)
            if posts:
                raw_posts.extend(posts)
                sources_used.append(f"local ({len(posts)} raw)")
            report_path = getattr(
                playwright,
                "last_run_report_path",
                None,
            )
            if report_path:
                collection_report_path = str(report_path)
                try:
                    report_payload = json.loads(
                        Path(report_path).read_text(encoding="utf-8")
                    )
                    query_results = [
                        {
                            "query": item.get("query", ""),
                            "status": item.get("status", ""),
                            "stop_reason": item.get("stop_reason", ""),
                            "summary": item.get("summary", {}),
                        }
                        for item in report_payload.get("queries", [])
                    ]
                except (OSError, json.JSONDecodeError) as exc:
                    logger.warning(
                        "Could not read collection report %s: %s",
                        report_path,
                        exc,
                    )
            interrupted = playwright.was_interrupted
        else:
            logger.error("PlaywrightCollector could not be loaded. Please run setup_playwright.py first.")
            interrupted = False
    else:
        interrupted = False

    if not raw_posts:
        logger.warning(f"No posts collected in phase {timeframe}.")
        output_paths = save_outputs([], [], suffix, target_dir)
        _print_summary(0, 0, 0, 0, 0, 0, sources_used, suffix)
        return {
            "timeframe": timeframe,
            "interrupted": interrupted,
            "sources": sources_used,
            "collection_report": collection_report_path,
            "queries": query_results,
            "stats": {
                "scanned": 0,
                "qualified": 0,
                "same_run_duplicates": 0,
                "historical_duplicates": 0,
                "cooldown": 0,
                "filtered_out": 0,
            },
            "outputs": [str(path) for path in output_paths],
        }

    logger.info(f"Total raw posts collected: {len(raw_posts)}")
    logger.info("Processing and filtering...")

    # ── Process + Dedup ───────────────────────────────────────────────────────
    qualified_leads = []
    rejected_posts = []

    stats = {
        "scanned": len(raw_posts),
        "qualified": 0,
        "same_run_duplicates": 0,
        "historical_duplicates": 0,
        "cooldown": 0,
        "filtered_out": 0,
    }

    for idx, post in enumerate(raw_posts, 1):
        identity = db.post_identity(post)
        if identity["activity_id"]:
            run_identity = f"activity:{identity['activity_id']}"
        elif identity["has_reliable_author"]:
            run_identity = (
                f"exact:{identity['author_identity']}:{identity['content_hash']}"
            )
        else:
            run_identity = ""

        if run_identity and run_identity in run_seen:
            logger.info("  ⏭️ Same-run definite duplicate skipped: %s", run_identity)
            stats["same_run_duplicates"] += 1
            continue

        historical_match = db.find_seen_duplicate(post)
        if historical_match is not None:
            logger.info(
                "  ⏭️ Historical duplicate skipped: %s (first seen %s)",
                historical_match["duplicate_reason"],
                historical_match["first_seen_at"],
            )
            stats["historical_duplicates"] += 1
            if run_identity:
                run_seen.add(run_identity)
            if not dry_run:
                db.touch_seen(
                    historical_match["id"],
                    run_id=run_id,
                    timeframe=timeframe,
                    activity_id=str(identity["activity_id"]),
                )
            continue

        if run_identity:
            run_seen.add(run_identity)

        lead, rejection_reason = process_post(post, idx)
        if not lead:
            post["rejection_reason"] = rejection_reason
            rejected_posts.append(post)
            stats["filtered_out"] += 1
            if not dry_run:
                db.record_seen(
                    post,
                    run_id=run_id,
                    timeframe=timeframe,
                    outcome="rejected",
                    rejection_reason=rejection_reason or "unknown",
                )
            continue

        # Preserve compatibility with qualified leads saved before the global
        # seen-post history was introduced.
        if identity["activity_id"]:
            # A new activity ID is a distinct LinkedIn post even when a
            # recruiter intentionally reused identical wording.
            is_dup = False
            in_cooldown = db.is_email_in_cooldown(
                lead["recruiter_email"]
            )
        else:
            is_dup, in_cooldown = db.is_duplicate(
                lead["post_key"],
                lead["recruiter_email"],
                legacy_post_url=lead.get("post_url", ""),
            )
        if is_dup:
            logger.info(
                "  ⏭️ Duplicate Skipped: %s for post identity %s",
                lead["recruiter_email"],
                lead["post_key"],
            )
            stats["historical_duplicates"] += 1
            if not dry_run:
                db.record_seen(
                    post,
                    run_id=run_id,
                    timeframe=timeframe,
                    outcome="historical_duplicate",
                    lead=lead,
                )
            continue
        if in_cooldown:
            stats["cooldown"] += 1
            lead["in_cooldown"] = True
        else:
            lead["in_cooldown"] = False

        qualified_leads.append(lead)
        stats["qualified"] += 1

        if not dry_run:
            db.record_seen(
                post,
                run_id=run_id,
                timeframe=timeframe,
                outcome="qualified",
                lead=lead,
            )
            db.save(lead)

        logger.info(
            f"  ✅ Lead #{stats['qualified']}: {lead['recruiter_email']} "
            f"(by {lead['recruiter_name']}, {lead['post_age_days']}d old, "
            f"score={lead['trust_score']})"
        )

    # ── Save outputs ──────────────────────────────────────────────────────────
    # Dry-run skips database mutation, but still writes inspectable artifacts
    # and the mail queue promised by the CLI help text.
    (
        jp,
        cp,
        rp,
        rejected_csv,
        mail_json,
        mail_jsonl,
        mail_csv,
    ) = save_outputs(
        qualified_leads,
        rejected_posts,
        suffix,
        target_dir,
    )
    logger.info(
        "Saved %d leads and %d rejected posts to:",
        len(qualified_leads),
        len(rejected_posts),
    )
    logger.info(f"  → {jp}")
    logger.info(f"  → {cp}")
    logger.info(f"  → {rp}")
    logger.info(f"  → {rejected_csv}")
    logger.info(f"  → {mail_json} (mail-system JSON)")
    logger.info(f"  → {mail_jsonl} (streaming JSONL)")
    logger.info(f"  → {mail_csv} (mail-system CSV)")
    if dry_run:
        logger.info("Dry run: database writes were skipped.")

    _print_summary(
        stats["scanned"],
        stats["qualified"],
        stats["same_run_duplicates"] + stats["historical_duplicates"],
        stats["cooldown"],
        stats["filtered_out"],
        db.get_total_count(),
        sources_used,
        suffix,
    )
    return {
        "timeframe": timeframe,
        "interrupted": interrupted,
        "sources": sources_used,
        "collection_report": collection_report_path,
        "queries": query_results,
        "stats": stats,
        "outputs": [
            str(jp),
            str(cp),
            str(rp),
            str(rejected_csv),
            str(mail_json),
            str(mail_jsonl),
            str(mail_csv),
        ],
    }


def role_label(query: str) -> str:
    quoted_parts = re.findall(r'"([^"]+)"', query)
    if len(quoted_parts) >= 2:
        return quoted_parts[1]
    return query


def print_roles(queries: list[str]) -> None:
    print("Active roles from roles.txt:")
    for index, query in enumerate(queries, 1):
        print(f"  {index}. {role_label(query)}")
        print(f"     {query}")


def select_queries(
    queries: list[str],
    selection: str,
) -> list[str]:
    """Select active role queries by 1-based number or label substring."""
    normalized = (selection or "all").strip()
    if normalized.lower() in {"all", "*"}:
        return list(queries)

    selected: list[str] = []
    for token in (part.strip() for part in normalized.split(",")):
        if not token:
            continue
        if token.isdigit():
            index = int(token)
            if not 1 <= index <= len(queries):
                raise ValueError(
                    f"Role number {index} is outside 1-{len(queries)}"
                )
            match = queries[index - 1]
        else:
            matches = [
                query
                for query in queries
                if token.lower() in role_label(query).lower()
                or token.lower() in query.lower()
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Role selector '{token}' matched {len(matches)} roles"
                )
            match = matches[0]
        if match not in selected:
            selected.append(match)

    if not selected:
        raise ValueError("No roles selected")
    return selected


def run(
    source: str = "all",
    dry_run: bool = False,
    queries: list[str] | None = None,
):
    setup_logging()
    active_queries = list(queries or SEARCH_QUERIES)
    if not active_queries:
        raise ValueError(
            "No active role searches. Uncomment at least one line in roles.txt."
        )
    logger = logging.getLogger("LinkedInCollector")
    logger.info(
        "Active role searches (%d): %s",
        len(active_queries),
        ", ".join(role_label(query) for query in active_queries),
    )
    run_dir = create_run_directory()
    run_id = run_dir.name
    run_seen: set[str] = set()
    db = DedupDatabase()
    summary_path = run_dir / "run_summary.json"
    run_summary = {
        "run_id": run_id,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
        "status": "running",
        "source": source,
        "dry_run": dry_run,
        "roles": [
            {"label": role_label(query), "query": query}
            for query in active_queries
        ],
        "phases": {},
        "run_directory": str(run_dir),
        "persistent_seen_posts": db.get_seen_count(),
    }
    _atomic_json(summary_path, run_summary)
    logger.info("Run outputs: %s", run_dir)

    # Phase 1: Last 24 Hours
    phase_24h = execute_collection_run(
        source,
        dry_run,
        timeframe="past-24h",
        suffix="_24h",
        queries=active_queries,
        run_seen=run_seen,
        run_dir=run_dir,
        run_id=run_id,
        db=db,
    )
    run_summary["phases"]["past_24h"] = phase_24h
    run_summary["persistent_seen_posts"] = db.get_seen_count()
    _atomic_json(summary_path, run_summary)
    if phase_24h["interrupted"]:
        logger.warning(
            "Run stopped after preserving partial 24-hour results. "
            "The seven-day phase was not started."
        )
        run_summary["status"] = "interrupted"
        run_summary["finished_at"] = datetime.now().isoformat(
            timespec="seconds"
        )
        _atomic_json(summary_path, run_summary)
        return run_dir
    
    # Phase 2: Past Week (7 days)
    phase_7d = execute_collection_run(
        source,
        dry_run,
        timeframe="past-week",
        suffix="_7d",
        queries=active_queries,
        run_seen=run_seen,
        run_dir=run_dir,
        run_id=run_id,
        db=db,
    )
    run_summary["phases"]["past_7d"] = phase_7d
    run_summary["persistent_seen_posts"] = db.get_seen_count()
    run_summary["status"] = (
        "interrupted" if phase_7d["interrupted"] else "completed"
    )
    run_summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _atomic_json(summary_path, run_summary)
    logger.info("Complete run folder: %s", run_dir)
    return run_dir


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
        logger.info(
            "  ℹ️  No new qualified leads in this phase. Review the "
            "run summary for feed exhaustion, historical duplicates, and "
            "filter counts."
        )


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
    parser.add_argument(
        "--roles",
        default="all",
        help=(
            "Comma-separated active role numbers or label fragments "
            "(default: all active lines in roles.txt)"
        ),
    )
    parser.add_argument(
        "--interactive-roles",
        action="store_true",
        help="Show active roles and ask for all or a comma-separated selection",
    )
    parser.add_argument(
        "--list-roles",
        action="store_true",
        help="List active roles from roles.txt and exit",
    )
    args = parser.parse_args()
    if args.list_roles:
        print_roles(SEARCH_QUERIES)
        raise SystemExit(0)
    selection = args.roles
    if args.interactive_roles:
        print_roles(SEARCH_QUERIES)
        selection = input(
            "Select 'all' or comma-separated role numbers/names: "
        ).strip() or "all"
    try:
        selected_queries = select_queries(SEARCH_QUERIES, selection)
    except ValueError as exc:
        parser.error(str(exc))
    run(
        source=args.source,
        dry_run=args.dry_run,
        queries=selected_queries,
    )
