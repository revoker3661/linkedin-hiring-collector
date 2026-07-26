"""Resume a run whose collector process stopped after writing checkpoints."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path

import main as app
from config import setup_logging
from processors.dedup import DedupDatabase


def load_checkpoint_posts(run_dir: Path, timeframe: str) -> list[dict]:
    """Merge all per-query checkpoint posts using their stable fingerprints."""
    merged: dict[str, dict] = {}
    pattern = f"playwright_*_{timeframe}_q*.json"
    for path in sorted((run_dir / "checkpoints").glob(pattern)):
        payload = json.loads(path.read_text(encoding="utf-8"))
        for post in payload.get("posts", []):
            fingerprint = post.get("content_fingerprint", "")
            if not fingerprint:
                continue
            existing = merged.get(fingerprint)
            if existing is None:
                merged[fingerprint] = post
            elif not existing.get("post_url") and post.get("post_url"):
                merged[fingerprint] = post
    return list(merged.values())


def checkpoint_query_results(run_dir: Path, timeframe: str) -> list[dict]:
    results = []
    pattern = f"playwright_*_{timeframe}_q*.json"
    for path in sorted((run_dir / "checkpoints").glob(pattern)):
        payload = json.loads(path.read_text(encoding="utf-8"))
        original_status = payload.get("status", "checkpoint_recovered")
        status = (
            "feed_exhausted_recovered"
            if original_status == "running"
            else original_status
        )
        results.append(
            {
                "query": payload.get("query", ""),
                "status": status,
                "stop_reason": (
                    "Recovered from the final atomic checkpoint"
                    if original_status == "running"
                    else "Recovered completed query checkpoint"
                ),
                "summary": {
                    "unique_cards": payload.get("unique_posts", 0),
                    "resolved_post_urls": payload.get(
                        "resolved_post_urls",
                        0,
                    ),
                },
            }
        )
    return results


class CheckpointReplayCollector:
    """Collector adapter used only to process an interrupted phase's files."""

    was_interrupted = False
    last_run_report_path = None

    def __init__(self, *, output_dir: Path, timeframe: str, **kwargs):
        self.output_dir = Path(output_dir)
        self.timeframe = timeframe

    def collect(self, queries: list[str]) -> list[dict]:
        return load_checkpoint_posts(self.output_dir, self.timeframe)


def resume_run(run_dir: Path) -> Path:
    run_dir = run_dir.resolve()
    summary_path = run_dir / "run_summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"Run summary not found: {summary_path}")

    setup_logging()
    logger = logging.getLogger("LinkedInCollector.Resume")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    queries = [item["query"] for item in summary.get("roles", [])]
    if not queries:
        raise ValueError("The run summary contains no role queries")

    run_id = summary.get("run_id") or run_dir.name
    dry_run = bool(summary.get("dry_run", False))
    database = DedupDatabase()
    run_seen: set[str] = set()
    summary["status"] = "resuming"
    summary["finished_at"] = None
    app._atomic_json(summary_path, summary)

    try:
        if "past_24h" not in summary.get("phases", {}):
            recovered_posts = load_checkpoint_posts(run_dir, "past-24h")
            if not recovered_posts:
                raise ValueError("No 24-hour checkpoint posts were found")
            logger.info(
                "Recovering %d unique 24-hour posts from checkpoints.",
                len(recovered_posts),
            )
            production_collector = app.PlaywrightCollector
            app.PlaywrightCollector = CheckpointReplayCollector
            try:
                phase_24h = app.execute_collection_run(
                    "local",
                    dry_run,
                    timeframe="past-24h",
                    suffix="_24h",
                    queries=queries,
                    run_seen=run_seen,
                    run_dir=run_dir,
                    run_id=run_id,
                    db=database,
                )
            finally:
                app.PlaywrightCollector = production_collector
            phase_24h["queries"] = checkpoint_query_results(
                run_dir,
                "past-24h",
            )
            phase_24h["recovered_from_checkpoints"] = True
            summary.setdefault("phases", {})["past_24h"] = phase_24h
            summary["persistent_seen_posts"] = database.get_seen_count()
            app._atomic_json(summary_path, summary)

        if "past_7d" not in summary.get("phases", {}):
            logger.info("Starting the missing seven-day phase.")
            phase_7d = app.execute_collection_run(
                "local",
                dry_run,
                timeframe="past-week",
                suffix="_7d",
                queries=queries,
                run_seen=run_seen,
                run_dir=run_dir,
                run_id=run_id,
                db=database,
            )
            summary.setdefault("phases", {})["past_7d"] = phase_7d
            summary["status"] = (
                "interrupted" if phase_7d["interrupted"] else "completed"
            )
        else:
            summary["status"] = "completed"

        summary["persistent_seen_posts"] = database.get_seen_count()
        summary["finished_at"] = datetime.now().isoformat(
            timespec="seconds"
        )
        app._atomic_json(summary_path, summary)
        logger.info("Resumed run finished: %s", run_dir)
        return run_dir
    except BaseException as exc:
        summary["status"] = (
            "interrupted" if isinstance(exc, KeyboardInterrupt) else "error"
        )
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["finished_at"] = datetime.now().isoformat(
            timespec="seconds"
        )
        app._atomic_json(summary_path, summary)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resume an interrupted timestamped collector run."
    )
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    resumed = resume_run(args.run_directory)
    print(json.dumps({"run_directory": str(resumed)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
