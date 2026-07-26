"""
processors/dedup.py

SQLite-based deduplication. Tracks seen (post identity, recruiter_email) pairs
across daily runs so you never email the same person twice about the same post.
Also tracks a "cooldown" — if a recruiter was contacted recently, skip them.
"""

import sqlite3
import logging
import hashlib
from contextlib import contextmanager
from datetime import datetime, timedelta

from config import DB_PATH
from collectors.linkedin_content import (
    activity_id_from_url,
    canonicalize_author_profile_url,
    normalize_text,
)

logger = logging.getLogger("LinkedInCollector.Dedup")

COOLDOWN_DAYS = 7  # Don't resurface the same recruiter+post within 7 days


class DedupDatabase:
    def __init__(self, db_path=None):
        self.db_path = db_path or DB_PATH
        self._init_db()

    @contextmanager
    def _get_conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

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
            conn.execute("""
                CREATE TABLE IF NOT EXISTS seen_posts (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    activity_id         TEXT,
                    content_hash        TEXT NOT NULL,
                    content_fingerprint TEXT NOT NULL,
                    author_identity     TEXT NOT NULL,
                    full_post           TEXT NOT NULL,
                    post_url            TEXT,
                    recruiter_email     TEXT,
                    job_role            TEXT,
                    outcome             TEXT NOT NULL,
                    rejection_reason    TEXT,
                    first_seen_at       TEXT NOT NULL,
                    last_seen_at        TEXT NOT NULL,
                    first_run_id        TEXT NOT NULL,
                    last_run_id         TEXT NOT NULL,
                    first_timeframe     TEXT NOT NULL,
                    last_timeframe      TEXT NOT NULL,
                    seen_count          INTEGER NOT NULL DEFAULT 1
                )
            """)
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_seen_activity
                ON seen_posts(activity_id)
                WHERE activity_id IS NOT NULL AND activity_id <> ''
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_seen_exact_content_author
                ON seen_posts(content_hash, author_identity)
            """)
            conn.commit()
        logger.debug(f"Database ready at {self.db_path}")

    @staticmethod
    def post_identity(post: dict) -> dict[str, str | bool]:
        """
        Build conservative identity material.

        A LinkedIn activity ID is definitive. Without it, exact content is
        definitive only when paired with a reliable author identity. Similar
        text, email, role, or template structure is never an automatic match.
        """
        text = normalize_text(post.get("full_post") or post.get("text", ""))
        author_profile = canonicalize_author_profile_url(
            post.get("author_profile_url")
        ) or ""
        author_name = normalize_text(post.get("author_name", "")).casefold()
        unreliable_names = {
            "",
            "unknown",
            "linkedin recruiter",
            "hiring contact",
        }
        author_identity = (
            author_profile
            or (f"name:{author_name}" if author_name not in unreliable_names else "")
        )
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        supplied_fingerprint = (
            post.get("content_fingerprint") or ""
        ).strip().lower()
        content_fingerprint = (
            supplied_fingerprint
            if len(supplied_fingerprint) == 64
            else hashlib.sha256(
                f"{author_identity}\n{text}".encode("utf-8")
            ).hexdigest()
        )
        activity_id = activity_id_from_url(post.get("post_url"))
        return {
            "activity_id": activity_id,
            "content_hash": content_hash,
            "content_fingerprint": content_fingerprint,
            "author_identity": author_identity,
            "full_post": text,
            "has_reliable_author": bool(author_identity),
        }

    def find_seen_duplicate(self, post: dict) -> dict | None:
        """
        Return a definite historical duplicate, never a fuzzy/template match.

        If the current card exposes an activity ID, only that ID can make it a
        duplicate. A different activity ID is a different LinkedIn post even
        when the recruiter reused identical text.
        """
        identity = self.post_identity(post)
        with self._get_conn() as conn:
            if identity["activity_id"]:
                row = conn.execute(
                    "SELECT * FROM seen_posts WHERE activity_id = ?",
                    (identity["activity_id"],),
                ).fetchone()
                if row is not None:
                    reason = "same_linkedin_activity_id"
                elif identity["has_reliable_author"]:
                    row = conn.execute(
                        """
                        SELECT * FROM seen_posts
                        WHERE content_hash = ? AND author_identity = ?
                          AND (activity_id IS NULL OR activity_id = '')
                        ORDER BY id
                        LIMIT 1
                        """,
                        (
                            identity["content_hash"],
                            identity["author_identity"],
                        ),
                    ).fetchone()
                    reason = "same_exact_content_and_author_prior_id_missing"
                else:
                    reason = ""
            elif identity["has_reliable_author"]:
                row = conn.execute(
                    """
                    SELECT * FROM seen_posts
                    WHERE content_hash = ? AND author_identity = ?
                    ORDER BY id
                    LIMIT 1
                    """,
                    (
                        identity["content_hash"],
                        identity["author_identity"],
                    ),
                ).fetchone()
                reason = "same_exact_content_and_author"
            else:
                row = None
                reason = ""

        if row is None:
            return None
        match = dict(row)
        match["duplicate_reason"] = reason
        return match

    def touch_seen(
        self,
        seen_post_id: int,
        *,
        run_id: str,
        timeframe: str,
        activity_id: str = "",
    ) -> None:
        """Record another observation without changing the original outcome."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._get_conn() as conn:
            conn.execute(
                """
                UPDATE seen_posts
                SET last_seen_at = ?, last_run_id = ?, last_timeframe = ?,
                    activity_id = COALESCE(
                        NULLIF(activity_id, ''),
                        NULLIF(?, '')
                    ),
                    seen_count = seen_count + 1
                WHERE id = ?
                """,
                (now, run_id, timeframe, activity_id, seen_post_id),
            )
            conn.commit()

    def record_seen(
        self,
        post: dict,
        *,
        run_id: str,
        timeframe: str,
        outcome: str,
        rejection_reason: str = "",
        lead: dict | None = None,
    ) -> int:
        """Persist every newly inspected post, qualified or rejected."""
        identity = self.post_identity(post)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lead = lead or {}
        activity_id = identity["activity_id"] or None
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                INSERT INTO seen_posts (
                    activity_id, content_hash, content_fingerprint,
                    author_identity, full_post, post_url, recruiter_email,
                    job_role, outcome, rejection_reason, first_seen_at,
                    last_seen_at, first_run_id, last_run_id, first_timeframe,
                    last_timeframe, seen_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    activity_id,
                    identity["content_hash"],
                    identity["content_fingerprint"],
                    identity["author_identity"],
                    identity["full_post"],
                    post.get("post_url", ""),
                    lead.get("recruiter_email", ""),
                    lead.get("job_role", ""),
                    outcome,
                    rejection_reason,
                    now,
                    now,
                    run_id,
                    run_id,
                    timeframe,
                    timeframe,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid)

    def is_duplicate(
        self,
        post_key: str,
        recruiter_email: str,
        legacy_post_url: str = "",
    ) -> tuple[bool, bool]:
        """
        Returns (is_duplicate, in_cooldown).
        - is_duplicate: True if this exact post identity+email was already saved.
        - in_cooldown: True if this email appeared in ANY post within the cooldown window.
        """
        cutoff = (datetime.now() - timedelta(days=COOLDOWN_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        with self._get_conn() as conn:
            # Check exact duplicate
            identities = [post_key]
            if legacy_post_url and legacy_post_url != post_key:
                identities.append(legacy_post_url)
            placeholders = ", ".join("?" for _ in identities)
            row = conn.execute(
                f"SELECT id FROM leads WHERE post_url IN ({placeholders}) "
                "AND recruiter_email = ?",
                (*identities, recruiter_email),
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

    def is_email_in_cooldown(self, recruiter_email: str) -> bool:
        cutoff = (
            datetime.now() - timedelta(days=COOLDOWN_DAYS)
        ).strftime("%Y-%m-%d %H:%M:%S")
        with self._get_conn() as conn:
            return conn.execute(
                """
                SELECT id FROM leads
                WHERE recruiter_email = ? AND collected_at >= ?
                LIMIT 1
                """,
                (recruiter_email, cutoff),
            ).fetchone() is not None

    def save(self, lead: dict) -> bool:
        """Save a qualified lead. Returns True if successfully inserted."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """INSERT OR IGNORE INTO leads
                       (post_url, recruiter_email, recruiter_name, job_role, trust_score, source, collected_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        lead.get("post_key") or lead["post_url"],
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

    def get_seen_count(self) -> int:
        with self._get_conn() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM seen_posts"
            ).fetchone()[0]

    def get_corporate_count(self) -> int:
        """Count leads with non-personal-email domains."""
        with self._get_conn() as conn:
            rows = conn.execute("SELECT recruiter_email FROM leads").fetchall()
            personal = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "rediffmail.com"}
            return sum(1 for r in rows if r["recruiter_email"].split("@")[-1] not in personal)
