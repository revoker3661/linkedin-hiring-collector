"""
SQLite Storage & Deduplication Engine for LinkedIn Hiring Post Collector.
Implements dual-level deduplication:
  1. Level 1: Composite Post Dedup (UNIQUE recruiter_email + post_url)
  2. Level 2: Global Email Cooldown (14-day window tracking)
"""

import sqlite3
import json
import csv
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Tuple, Any, Optional

logger = logging.getLogger("LinkedInCollector.Database")

from contextlib import contextmanager

class LeadsDatabase:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Initializes database schema and indexes."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Leads Table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recruiter_email TEXT NOT NULL,
                all_emails TEXT,
                recruiter_name TEXT,
                recruiter_role TEXT,
                job_role TEXT,
                post_url TEXT NOT NULL,
                post_snippet TEXT,
                full_post TEXT,
                is_india BOOLEAN DEFAULT 1,
                post_age_days REAL DEFAULT -1.0,
                is_corporate_email BOOLEAN DEFAULT 0,
                trust_score INTEGER DEFAULT 70,
                review_needed BOOLEAN DEFAULT 0,
                in_cooldown BOOLEAN DEFAULT 0,
                scam_flags TEXT,
                source TEXT,
                collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(recruiter_email, post_url)
            );
            """)

            # Graceful migration for existing databases
            for col_def in ["recruiter_role TEXT", "full_post TEXT"]:
                try:
                    cursor.execute(f"ALTER TABLE leads ADD COLUMN {col_def};")
                except Exception:
                    pass

            # Indexes for ultra-fast lookup
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_email ON leads(recruiter_email);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_collected_at ON leads(collected_at);")

            # Collection Runs Table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS collection_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                total_posts_scanned INTEGER DEFAULT 0,
                qualified_leads_found INTEGER DEFAULT 0,
                duplicates_skipped INTEGER DEFAULT 0,
                cooldown_skipped INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                sources_used TEXT
            );
            """)
            conn.commit()
            logger.info(f"Database initialized at {self.db_path}")

    def is_post_duplicate(self, recruiter_email: str, post_url: str) -> bool:
        """Level 1 Dedup: Checks if exact email + post_url combination exists."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM leads WHERE recruiter_email = ? AND post_url = ? LIMIT 1;",
                (recruiter_email.lower().strip(), post_url.strip())
            )
            return cursor.fetchone() is not None

    def is_email_in_cooldown(self, recruiter_email: str, cooldown_days: int = 14) -> Tuple[bool, Optional[str]]:
        """
        Level 2 Dedup: Checks if email address was captured within the last N days.
        Returns (is_in_cooldown, last_seen_iso_date).
        """
        email_clean = recruiter_email.lower().strip()
        cutoff_date = (datetime.now(timezone.utc) - timedelta(days=cooldown_days)).isoformat()
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT collected_at FROM leads WHERE recruiter_email = ? AND collected_at >= ? ORDER BY collected_at DESC LIMIT 1;",
                (email_clean, cutoff_date)
            )
            row = cursor.fetchone()
            if row:
                return True, row["collected_at"]
            return False, None

    def save_lead(self, lead: Dict[str, Any], cooldown_days: int = 14) -> Tuple[bool, str]:
        """
        Saves a lead dictionary into SQLite enforcing dual-level deduplication.
        Returns (success_bool, status_str) where status_str in ["saved", "duplicate_post", "in_cooldown"].
        """
        email = lead.get("recruiter_email", "").lower().strip()
        post_url = lead.get("post_url", "").strip()

        if not email or not post_url:
            return False, "invalid_lead_data"

        # Level 1: Post Level Duplicate Check
        if self.is_post_duplicate(email, post_url):
            return False, "duplicate_post"

        # Level 2: Email Cooldown Check
        in_cooldown, _ = self.is_email_in_cooldown(email, cooldown_days=cooldown_days)

        all_emails_str = json.dumps(lead.get("all_emails", [email]))
        scam_flags_str = json.dumps(lead.get("scam_flags", []))

        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                full_text = lead.get("full_post") or lead.get("post_snippet") or ""
                cursor.execute("""
                INSERT INTO leads (
                    recruiter_email, all_emails, recruiter_name, recruiter_role, job_role,
                    post_url, post_snippet, full_post, is_india, post_age_days,
                    is_corporate_email, trust_score, review_needed, in_cooldown,
                    scam_flags, source, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP);
                """, (
                    email,
                    all_emails_str,
                    lead.get("recruiter_name", "Unknown Recruiter"),
                    lead.get("recruiter_role", "Hiring Contact / Recruiter"),
                    lead.get("job_role", "General AI/Python Developer"),
                    post_url,
                    full_text[:300].replace("\n", " "),
                    full_text,
                    1 if lead.get("is_india", True) else 0,
                    float(lead.get("post_age_days", -1.0)),
                    1 if lead.get("is_corporate_email", False) else 0,
                    int(lead.get("trust_score", 70)),
                    1 if lead.get("review_needed", False) else 0,
                    1 if in_cooldown else 0,
                    scam_flags_str,
                    lead.get("source", "unknown")
                ))
                conn.commit()
                status = "in_cooldown" if in_cooldown else "saved"
                return True, status
            except sqlite3.IntegrityError:
                return False, "duplicate_post"
            except Exception as e:
                logger.error(f"Error saving lead {email}: {e}")
                return False, "db_error"

    def log_run(self, stats: Dict[str, Any]) -> None:
        """Records collection run metrics into collection_runs table."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO collection_runs (
                total_posts_scanned, qualified_leads_found, duplicates_skipped,
                cooldown_skipped, errors, sources_used
            ) VALUES (?, ?, ?, ?, ?, ?);
            """, (
                stats.get("total_scanned", 0),
                stats.get("qualified_found", 0),
                stats.get("duplicates_skipped", 0),
                stats.get("cooldown_skipped", 0),
                stats.get("errors", 0),
                stats.get("sources_used", "none")
            ))
            conn.commit()

    def export_to_json(self, output_path: Path, exclude_cooldown: bool = False) -> int:
        """Exports all qualified leads to JSON file. Returns count exported."""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        query = "SELECT * FROM leads"
        if exclude_cooldown:
            query += " WHERE in_cooldown = 0"
        query += " ORDER BY id DESC;"

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
            
            leads_list = []
            for row in rows:
                item = dict(row)
                item["all_emails"] = json.loads(item["all_emails"]) if item["all_emails"] else []
                item["scam_flags"] = json.loads(item["scam_flags"]) if item["scam_flags"] else []
                item["is_india"] = bool(item["is_india"])
                item["is_corporate_email"] = bool(item["is_corporate_email"])
                item["review_needed"] = bool(item["review_needed"])
                item["in_cooldown"] = bool(item["in_cooldown"])
                leads_list.append(item)

            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(leads_list, f, indent=2, ensure_ascii=True)

            logger.info(f"Exported {len(leads_list)} leads to JSON at {output_path}")
            return len(leads_list)

    def export_to_csv(self, output_path: Path, exclude_cooldown: bool = False) -> int:
        """Exports all qualified leads to CSV file with automation-ready headers."""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        query = "SELECT * FROM leads"
        if exclude_cooldown:
            query += " WHERE in_cooldown = 0"
        query += " ORDER BY id DESC;"

        headers = [
            "recruiter_email", "recruiter_name", "recruiter_role", "job_role", "post_url",
            "trust_score", "is_corporate_email", "review_needed", "in_cooldown",
            "post_age_days", "source", "collected_at", "full_post", "post_snippet"
        ]

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()

            with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
                writer.writeheader()
                for row in rows:
                    writer.writerow(dict(row))

            logger.info(f"Exported {len(rows)} leads to CSV at {output_path}")
            return len(rows)

    def get_summary_stats(self) -> Dict[str, Any]:
        """Returns total leads count, corporate email count, and fresh lead count."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) as total FROM leads;")
            total = cursor.fetchone()["total"]

            cursor.execute("SELECT COUNT(*) as corp FROM leads WHERE is_corporate_email = 1;")
            corp = cursor.fetchone()["corp"]

            cursor.execute("SELECT COUNT(*) as fresh FROM leads WHERE in_cooldown = 0;")
            fresh = cursor.fetchone()["fresh"]

            return {"total_leads": total, "corporate_leads": corp, "fresh_leads": fresh}
