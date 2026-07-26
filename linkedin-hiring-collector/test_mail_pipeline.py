import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
import resume_run as resume_module
from collectors.playwright_collector import PlaywrightCollector
from config import (
    PLAYWRIGHT_END_CONFIRMATIONS,
    SEARCH_QUERIES,
    load_search_queries,
)
from processors.dedup import DedupDatabase
from processors.filter import process_post


SAMPLE_POST = {
    "full_post": (
        "We are hiring an AI Engineer for our India engineering team in "
        "Bengaluru. Interested candidates should send their resume and a "
        "short introduction to careers@acmeai.in. Experience with Python, "
        "LLMs, and production machine learning systems is preferred."
    ),
    "author_name": "Example Recruiter",
    "author_role": "Technical Recruiter",
    "author_profile_url": "https://www.linkedin.com/in/example-recruiter",
    "post_url": "",
    "content_fingerprint": "a" * 64,
    "age_days": 1,
    "posted_date": "recent",
    "source": "playwright_local",
}


class ContentFirstPipelineTests(unittest.TestCase):
    def test_missing_permalink_uses_content_identity(self):
        lead, reason = process_post(SAMPLE_POST, 1)
        self.assertIsNone(reason)
        self.assertEqual(lead["post_url"], "")
        self.assertEqual(
            lead["post_key"],
            f"linkedin-content:{'a' * 64}",
        )
        self.assertEqual(lead["content_fingerprint"], "a" * 64)

    def test_mail_queue_is_one_complete_post_per_line(self):
        lead, _ = process_post(SAMPLE_POST, 1)
        lead["in_cooldown"] = False

        with tempfile.TemporaryDirectory() as temporary_dir:
            output_dir = Path(temporary_dir)
            with patch.object(main, "OUTPUT_DIR", output_dir):
                (
                    _,
                    _,
                    _,
                    _,
                    queue_json_path,
                    queue_jsonl_path,
                    queue_csv_path,
                ) = main.save_outputs(
                    [lead],
                    [],
                    "_test",
                )

            lines = queue_jsonl_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            queued = json.loads(lines[0])
            self.assertEqual(queued["full_post"], SAMPLE_POST["full_post"])
            self.assertEqual(
                queued["recipient_email"],
                "careers@acmeai.in",
            )
            self.assertIsNone(queued["post_url"])
            self.assertEqual(queued["post_key"], lead["post_key"])
            self.assertEqual(queued["mail_status"], "pending")
            self.assertEqual(
                json.loads(queue_json_path.read_text(encoding="utf-8"))[0][
                    "queue_id"
                ],
                queued["queue_id"],
            )
            with open(queue_csv_path, encoding="utf-8-sig", newline="") as file:
                csv_rows = list(csv.DictReader(file))
            self.assertEqual(len(csv_rows), 1)
            self.assertEqual(csv_rows[0]["full_post"], SAMPLE_POST["full_post"])

    def test_database_deduplicates_content_identity_without_url(self):
        lead, _ = process_post(SAMPLE_POST, 1)
        with tempfile.TemporaryDirectory() as temporary_dir:
            database_path = Path(temporary_dir) / "leads.db"
            with patch("processors.dedup.DB_PATH", database_path):
                database = DedupDatabase()
                self.assertTrue(database.save(lead))
                duplicate, _ = database.is_duplicate(
                    lead["post_key"],
                    lead["recruiter_email"],
                )
        self.assertTrue(duplicate)

    def test_permalink_does_not_change_content_dedup_key(self):
        post = {
            **SAMPLE_POST,
            "post_url": (
                "https://www.linkedin.com/feed/update/"
                "urn:li:activity:123456789"
            ),
        }
        lead, reason = process_post(post, 1)
        self.assertIsNone(reason)
        self.assertEqual(
            lead["post_key"],
            f"linkedin-content:{'a' * 64}",
        )

    def test_foreign_market_post_is_rejected_even_with_india_city(self):
        post = {
            **SAMPLE_POST,
            "full_post": (
                SAMPLE_POST["full_post"]
                + " Executive search across Mumbai, USA, Canada, UK, "
                "Australia, Germany, and Netherlands."
            ),
        }
        lead, reason = process_post(post, 1)
        self.assertIsNone(lead)
        self.assertEqual(reason, "not India")

    def test_candidate_open_to_work_post_is_rejected(self):
        post = {
            **SAMPLE_POST,
            "full_post": (
                "Open to Work — AI/ML Engineer and immediate joiner in Mumbai, "
                "India. I am actively seeking a Generative AI, RAG, or Agentic "
                "AI role. Please contact me at candidate@acmeai.in. "
                "My experience includes Python and machine learning systems."
            ),
        }
        lead, reason = process_post(post, 1)
        self.assertIsNone(lead)
        self.assertEqual(reason, "candidate open to work")

    def test_placeholder_email_is_rejected(self):
        post = {
            **SAMPLE_POST,
            "full_post": SAMPLE_POST["full_post"].replace(
                "careers@acmeai.in",
                "hiring@example.com",
            ),
        }
        lead, reason = process_post(post, 1)
        self.assertIsNone(lead)
        self.assertEqual(reason, "no email found")


class RoleAndTargetTests(unittest.TestCase):
    def test_six_roles_are_active_by_default(self):
        self.assertGreaterEqual(len(SEARCH_QUERIES), 6)

    def test_role_file_ignores_comments(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            role_path = Path(temporary_dir) / "roles.txt"
            role_path.write_text(
                '# comment\n"Hiring" AND "AI Engineer"\n\n'
                '# "Hiring" AND "NLP"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                load_search_queries(role_path),
                ['"Hiring" AND "AI Engineer"'],
            )

    def test_terminal_role_selection_accepts_numbers_and_names(self):
        selected = main.select_queries(SEARCH_QUERIES, "1,Data Scientist")
        self.assertEqual(selected[0], SEARCH_QUERIES[0])
        self.assertIn("Data Scientist", selected[1])

    def test_timeframe_defaults_are_100_and_150(self):
        collector_24h = PlaywrightCollector(timeframe="past-24h")
        collector_7d = PlaywrightCollector(timeframe="past-week")
        self.assertEqual(collector_24h.settings.target_unique_posts, 100)
        self.assertEqual(collector_7d.settings.target_unique_posts, 150)
        self.assertEqual(PLAYWRIGHT_END_CONFIRMATIONS, 5)
        self.assertEqual(collector_24h.settings.end_confirmations, 5)
        self.assertEqual(collector_7d.settings.end_confirmations, 5)

    def test_run_directories_are_timestamped_and_collision_safe(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            first = main.create_run_directory(Path(temporary_dir))
            second = main.create_run_directory(Path(temporary_dir))
            self.assertEqual(first.parent, Path(temporary_dir) / "runs")
            self.assertEqual(second.parent, first.parent)
            self.assertNotEqual(first, second)
            self.assertRegex(first.name, r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
            self.assertTrue(second.name.endswith("_02"))

    def test_complete_run_keeps_all_artifacts_in_one_run_folder(self):
        class FakeCollector:
            was_interrupted = False

            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def collect(self, queries):
                return [dict(SAMPLE_POST)]

        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            database = DedupDatabase(root / "history.db")
            with (
                patch.object(main, "OUTPUT_DIR", root / "output"),
                patch.object(main, "DedupDatabase", return_value=database),
                patch.object(main, "PlaywrightCollector", FakeCollector),
            ):
                run_dir = main.run(
                    source="local",
                    queries=[SEARCH_QUERIES[0]],
                )

            expected = {
                "qualified_leads_24h.json",
                "qualified_leads_24h.csv",
                "rejected_posts_24h.json",
                "rejected_posts_24h.csv",
                "mail_queue_24h.json",
                "mail_queue_24h.jsonl",
                "mail_queue_24h.csv",
                "qualified_leads_7d.json",
                "qualified_leads_7d.csv",
                "rejected_posts_7d.json",
                "rejected_posts_7d.csv",
                "mail_queue_7d.json",
                "mail_queue_7d.jsonl",
                "mail_queue_7d.csv",
                "run_summary.json",
            }
            self.assertTrue(expected.issubset(
                {path.name for path in run_dir.iterdir()}
            ))
            summary = json.loads(
                (run_dir / "run_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["status"], "completed")
            self.assertIn("past_24h", summary["phases"])
            self.assertIn("past_7d", summary["phases"])

    def test_atomic_replace_retries_transient_windows_lock(self):
        temporary = MagicMock()
        destination = Path("destination.json")
        temporary.replace.side_effect = [
            PermissionError("temporarily locked"),
            PermissionError("temporarily locked"),
            None,
        ]
        with patch.object(main.time, "sleep") as sleep:
            main._replace_with_retry(temporary, destination)
        self.assertEqual(temporary.replace.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_checkpoint_writes_json_and_csv(self):
        rows = {
            "a" * 64: {
                **SAMPLE_POST,
                "email_candidates": ["careers@acmeai.in"],
                "search_query": SEARCH_QUERIES[0],
                "first_seen_cycle": 1,
            }
        }
        with tempfile.TemporaryDirectory() as temporary_dir:
            path = Path(temporary_dir) / "checkpoint.json"
            PlaywrightCollector._write_checkpoint(
                path,
                SEARCH_QUERIES[0],
                "running",
                rows,
            )
            self.assertTrue(path.exists())
            self.assertTrue(path.with_suffix(".csv").exists())
            self.assertTrue(
                path.with_name(path.stem + "_qualified.csv").exists()
            )

    def test_keyboard_interrupt_returns_and_checkpoints_partial_posts(self):
        collector = PlaywrightCollector(
            timeframe="past-24h",
            target_posts=10,
        )
        partial_post = {
            **SAMPLE_POST,
            "search_query": SEARCH_QUERIES[0],
            "first_seen_cycle": 1,
        }

        fake_context = MagicMock()
        fake_context.pages = [MagicMock()]
        fake_playwright = MagicMock()
        fake_playwright.chromium.launch_persistent_context.return_value = (
            fake_context
        )
        fake_manager = MagicMock()
        fake_manager.__enter__.return_value = fake_playwright

        def interrupt_after_one_post(page, query, query_index):
            collector._active_seen = {
                partial_post["content_fingerprint"]: partial_post
            }
            collector._active_checkpoint_path = Path("partial.json")
            collector._active_query = query
            raise KeyboardInterrupt

        with (
            patch(
                "collectors.playwright_collector.sync_playwright",
                return_value=fake_manager,
            ),
            patch.object(collector, "_is_authenticated", return_value=True),
            patch.object(collector, "_grant_clipboard_permissions"),
            patch.object(
                collector,
                "_collect_query_with_retries",
                side_effect=interrupt_after_one_post,
            ),
            patch.object(collector, "_write_checkpoint") as checkpoint,
            patch.object(
                collector,
                "_write_run_report",
                return_value=Path("report.json"),
            ),
        ):
            posts = collector.collect([SEARCH_QUERIES[0]])

        self.assertTrue(collector.was_interrupted)
        self.assertEqual(posts, [partial_post])
        checkpoint.assert_called_once()
        self.assertEqual(checkpoint.call_args.args[2], "interrupted")
        fake_context.close.assert_called_once()


class PersistentHistoryTests(unittest.TestCase):
    def make_database(self, temporary_dir: str) -> DedupDatabase:
        return DedupDatabase(Path(temporary_dir) / "history.db")

    def test_same_activity_id_is_a_definite_duplicate(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            first = {
                **SAMPLE_POST,
                "post_url": (
                    "https://www.linkedin.com/feed/update/"
                    "urn:li:activity:111"
                ),
            }
            database.record_seen(
                first,
                run_id="run-one",
                timeframe="past-24h",
                outcome="qualified",
            )
            changed_text = {
                **first,
                "full_post": first["full_post"] + " Updated requirements.",
            }
            match = database.find_seen_duplicate(changed_text)
            self.assertIsNotNone(match)
            self.assertEqual(
                match["duplicate_reason"],
                "same_linkedin_activity_id",
            )

    def test_different_activity_ids_are_distinct_even_with_same_text(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            first = {
                **SAMPLE_POST,
                "post_url": (
                    "https://www.linkedin.com/feed/update/"
                    "urn:li:activity:111"
                ),
            }
            database.record_seen(
                first,
                run_id="run-one",
                timeframe="past-24h",
                outcome="qualified",
            )
            repost = {
                **first,
                "post_url": (
                    "https://www.linkedin.com/feed/update/"
                    "urn:li:activity:222"
                ),
            }
            self.assertIsNone(database.find_seen_duplicate(repost))

    def test_later_activity_id_links_to_prior_exact_no_url_record(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            database.record_seen(
                SAMPLE_POST,
                run_id="run-one",
                timeframe="past-24h",
                outcome="qualified",
            )
            later_with_id = {
                **SAMPLE_POST,
                "post_url": (
                    "https://www.linkedin.com/feed/update/"
                    "urn:li:activity:333"
                ),
            }
            match = database.find_seen_duplicate(later_with_id)
            self.assertIsNotNone(match)
            self.assertEqual(
                match["duplicate_reason"],
                "same_exact_content_and_author_prior_id_missing",
            )

    def test_exact_text_and_same_author_without_id_is_duplicate(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            database.record_seen(
                SAMPLE_POST,
                run_id="run-one",
                timeframe="past-24h",
                outcome="rejected",
                rejection_reason="not India",
            )
            match = database.find_seen_duplicate(dict(SAMPLE_POST))
            self.assertIsNotNone(match)
            self.assertEqual(
                match["duplicate_reason"],
                "same_exact_content_and_author",
            )
            self.assertEqual(database.get_seen_count(), 1)

    def test_same_template_different_role_is_not_skipped(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            database.record_seen(
                SAMPLE_POST,
                run_id="run-one",
                timeframe="past-24h",
                outcome="qualified",
            )
            different_role = {
                **SAMPLE_POST,
                "full_post": SAMPLE_POST["full_post"].replace(
                    "AI Engineer",
                    "Data Engineer",
                ),
            }
            self.assertIsNone(
                database.find_seen_duplicate(different_role)
            )

    def test_exact_template_from_different_author_is_not_skipped(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            database.record_seen(
                SAMPLE_POST,
                run_id="run-one",
                timeframe="past-24h",
                outcome="qualified",
            )
            other_author = {
                **SAMPLE_POST,
                "author_name": "Different Recruiter",
                "author_profile_url": (
                    "https://www.linkedin.com/in/different-recruiter"
                ),
            }
            self.assertIsNone(database.find_seen_duplicate(other_author))

    def test_missing_reliable_author_never_auto_skips_by_text(self):
        with tempfile.TemporaryDirectory() as temporary_dir:
            database = self.make_database(temporary_dir)
            unknown = {
                **SAMPLE_POST,
                "author_name": "Unknown",
                "author_profile_url": "",
            }
            database.record_seen(
                unknown,
                run_id="run-one",
                timeframe="past-24h",
                outcome="rejected",
            )
            self.assertIsNone(database.find_seen_duplicate(unknown))

    def test_second_run_skips_only_the_historical_exact_post(self):
        class FakeCollector:
            was_interrupted = False

            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def collect(self, queries):
                return [dict(SAMPLE_POST)]

        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            first_run_dir = root / "runs" / "run-one"
            second_run_dir = root / "runs" / "run-two"
            first_run_dir.mkdir(parents=True)
            second_run_dir.mkdir(parents=True)
            database = DedupDatabase(root / "history.db")

            with patch.object(main, "PlaywrightCollector", FakeCollector):
                first_result = main.execute_collection_run(
                    "local",
                    False,
                    "past-24h",
                    "_24h",
                    [SEARCH_QUERIES[0]],
                    set(),
                    run_dir=first_run_dir,
                    run_id="run-one",
                    db=database,
                )
                second_result = main.execute_collection_run(
                    "local",
                    False,
                    "past-week",
                    "_7d",
                    [SEARCH_QUERIES[0]],
                    set(),
                    run_dir=second_run_dir,
                    run_id="run-two",
                    db=database,
                )

            self.assertEqual(first_result["stats"]["qualified"], 1)
            self.assertEqual(
                second_result["stats"]["historical_duplicates"],
                1,
            )
            self.assertEqual(database.get_seen_count(), 1)
            self.assertEqual(
                json.loads(
                    (
                        second_run_dir / "qualified_leads_7d.json"
                    ).read_text(encoding="utf-8")
                ),
                [],
            )
            self.assertTrue(
                (first_run_dir / "rejected_posts_24h.csv").exists()
            )
            self.assertTrue(
                (second_run_dir / "mail_queue_7d.csv").exists()
            )


class RunRecoveryTests(unittest.TestCase):
    def test_resume_replays_24h_checkpoint_then_runs_7d(self):
        class FakeSevenDayCollector:
            was_interrupted = False
            last_run_report_path = None

            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def collect(self, queries):
                return [dict(SAMPLE_POST)]

        with tempfile.TemporaryDirectory() as temporary_dir:
            run_dir = Path(temporary_dir) / "output" / "runs" / "run-one"
            checkpoint_dir = run_dir / "checkpoints"
            checkpoint_dir.mkdir(parents=True)
            summary = {
                "run_id": "run-one",
                "started_at": "2026-07-26T00:00:00",
                "finished_at": None,
                "status": "running",
                "source": "local",
                "dry_run": False,
                "roles": [
                    {
                        "label": "AI Engineer",
                        "query": SEARCH_QUERIES[0],
                    }
                ],
                "phases": {},
                "run_directory": str(run_dir),
            }
            (run_dir / "run_summary.json").write_text(
                json.dumps(summary),
                encoding="utf-8",
            )
            checkpoint = {
                "query": SEARCH_QUERIES[0],
                "status": "running",
                "unique_posts": 1,
                "resolved_post_urls": 0,
                "posts": [SAMPLE_POST],
            }
            (
                checkpoint_dir
                / "playwright_20260726_000000_past-24h_q01_test.json"
            ).write_text(json.dumps(checkpoint), encoding="utf-8")
            database = DedupDatabase(Path(temporary_dir) / "history.db")

            with (
                patch.object(
                    resume_module,
                    "DedupDatabase",
                    return_value=database,
                ),
                patch.object(
                    main,
                    "PlaywrightCollector",
                    FakeSevenDayCollector,
                ),
            ):
                resumed = resume_module.resume_run(run_dir)

            self.assertEqual(resumed, run_dir.resolve())
            final_summary = json.loads(
                (run_dir / "run_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(final_summary["status"], "completed")
            self.assertTrue(
                final_summary["phases"]["past_24h"][
                    "recovered_from_checkpoints"
                ]
            )
            self.assertIn("past_7d", final_summary["phases"])
            self.assertTrue(
                (run_dir / "qualified_leads_24h.json").exists()
            )
            self.assertTrue(
                (run_dir / "qualified_leads_7d.json").exists()
            )


if __name__ == "__main__":
    unittest.main()
