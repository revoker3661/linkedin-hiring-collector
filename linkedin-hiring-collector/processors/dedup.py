"""
processors/dedup.py

SQLite-based deduplication. Tracks seen (post_url, recruiter_email) pairs
across daily runs so you never email the same person twice about the same post.
Also tracks a "cooldown" — if a recruiter was contacted recently, skip them.
"""

import sqlite3
import logging
from datetime import datetime, timedelta
from pathlib import Path

from config import DB_PATH

logger = logging.getLogger("LinkedInCollector.Dedup")

COOLDOWN_DAYS = 7  # Don't resurface the same recruiter+post within 7 days


class DedupDatabase:
    def __init__(self):
        self.db_path = DB_PATH
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """Create tables if they don't exist."""
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS leads (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_url        TEXT NOT NULL,
                    recruiter_email TEXT NOT NULL,
                    recruiter_name  TEXT,
                    job_role        TEXT,
                    trust_score     INTEGER,
                    source          TEXT,
                    collected_at    TEXT NOT NULL,
                    UNIQUE(post_url, recruiter_email)
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_email ON leads(recruiter_email)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_url ON leads(post_url)
            """)
            conn.commit()
        logger.debug(f"Database ready at {self.db_path}")

    def is_duplicate(self, post_url: str, recruiter_email: str) -> tuple[bool, bool]:
        """
        Returns (is_duplicate, in_cooldown).
        - is_duplicate: True if this exact post+email was already saved.
        - in_cooldown: True if this email appeared in ANY post within the cooldown window.
        """
        cutoff = (datetime.now() - timedelta(days=COOLDOWN_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        with self._get_conn() as conn:
            # Check exact duplicate
            row = conn.execute(
                "SELECT id FROM leads WHERE post_url = ? AND recruiter_email = ?",
                (post_url, recruiter_email)
            ).fetchone()
            if row:
                return True, False

            # Check cooldown
            recent = conn.execute(
                "SELECT id FROM leads WHERE recruiter_email = ? AND collected_at >= ?",
                (recruiter_email, cutoff)
            ).fetchone()
            if recent:
                return False, True

        return False, False

    def save(self, lead: dict) -> bool:
        """Save a qualified lead. Returns True if successfully inserted."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """INSERT OR IGNORE INTO leads
                       (post_url, recruiter_email, recruiter_name, job_role, trust_score, source, collected_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        lead["post_url"],
                        lead["recruiter_email"],
                        lead.get("recruiter_name", ""),
                        lead.get("job_role", ""),
                        lead.get("trust_score", 0),
                        lead.get("source", ""),
                        lead.get("collected_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                    )
                )
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"DB save error: {e}")
            return False

    def get_total_count(self) -> int:
        with self._get_conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]

    def get_corporate_count(self) -> int:
        """Count leads with non-personal-email domains."""
        with self._get_conn() as conn:
            rows = conn.execute("SELECT recruiter_email FROM leads").fetchall()
            personal = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "rediffmail.com"}
            return sum(1 for r in rows if r["recruiter_email"].split("@")[-1] not in personal)
