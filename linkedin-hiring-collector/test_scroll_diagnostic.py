import unittest

from diagnose_scroll import (
    canonicalize_direct_post_url,
    normalize_text,
    text_fingerprint,
)


class DirectPostUrlTests(unittest.TestCase):
    def test_canonicalizes_activity_url(self):
        url = (
            "https://www.linkedin.com/feed/update/"
            "urn:li:activity:1234567890/?trackingId=abc"
        )
        self.assertEqual(
            canonicalize_direct_post_url(url),
            "https://www.linkedin.com/feed/update/urn:li:activity:1234567890",
        )

    def test_accepts_genuine_post_slug_with_activity_id(self):
        url = (
            "https://www.linkedin.com/posts/person_hiring-activity-1234567890-abc"
            "?utm_source=share"
        )
        self.assertEqual(
            canonicalize_direct_post_url(url),
            "https://www.linkedin.com/posts/person_hiring-activity-1234567890-abc",
        )

    def test_accepts_current_share_permalink_shape(self):
        self.assertEqual(
            canonicalize_direct_post_url(
                "https://www.linkedin.com/posts/person_hiring-share-"
                "7486880872709791744-M554/?utm_source=share"
            ),
            "https://www.linkedin.com/posts/person_hiring-share-"
            "7486880872709791744-M554",
        )

    def test_rejects_profile_and_generic_company_posts(self):
        self.assertIsNone(
            canonicalize_direct_post_url("https://www.linkedin.com/in/example/")
        )
        self.assertIsNone(
            canonicalize_direct_post_url(
                "https://www.linkedin.com/company/example/posts/"
            )
        )


class FingerprintTests(unittest.TestCase):
    def test_whitespace_does_not_change_fingerprint(self):
        first = "We are hiring\n\nAI Engineers"
        second = "  We   are hiring AI Engineers  "
        self.assertEqual(normalize_text(first), normalize_text(second))
        self.assertEqual(text_fingerprint(first), text_fingerprint(second))


if __name__ == "__main__":
    unittest.main()
