import unittest

from collectors.linkedin_content import (
    FeedProgress,
    activity_id_from_url,
    canonicalize_author_profile_url,
    canonicalize_direct_post_url,
    content_fingerprint,
    direct_post_url_from_values,
    is_permalink_candidate,
    parse_age_days,
    parse_card_header,
)


class UrlIdentityTests(unittest.TestCase):
    def test_canonicalizes_activity_permalink(self):
        self.assertEqual(
            canonicalize_direct_post_url(
                "https://www.linkedin.com/feed/update/urn:li:activity:123/?x=1"
            ),
            "https://www.linkedin.com/feed/update/urn:li:activity:123",
        )

    def test_extracts_encoded_activity_urn_from_metadata(self):
        self.assertEqual(
            direct_post_url_from_values(
                ["tracking=urn%3Ali%3Aactivity%3A987654321"]
            ),
            "https://www.linkedin.com/feed/update/urn:li:activity:987654321",
        )

    def test_extracts_stable_activity_id_from_both_permalink_shapes(self):
        self.assertEqual(
            activity_id_from_url(
                "https://www.linkedin.com/feed/update/"
                "urn:li:activity:123456789"
            ),
            "123456789",
        )
        self.assertEqual(
            activity_id_from_url(
                "https://www.linkedin.com/posts/person_hiring-share-"
                "987654321-AbCd"
            ),
            "987654321",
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

    def test_rejects_profile_and_generic_company_posts_page(self):
        self.assertIsNone(
            canonicalize_direct_post_url("https://www.linkedin.com/in/person/")
        )
        self.assertIsNone(
            canonicalize_direct_post_url(
                "https://www.linkedin.com/company/example/posts/"
            )
        )

    def test_canonicalizes_author_profile(self):
        self.assertEqual(
            canonicalize_author_profile_url("/in/person/?trk=feed"),
            "https://www.linkedin.com/in/person",
        )

    def test_fingerprint_is_stable_across_whitespace(self):
        first = content_fingerprint(
            "We are  hiring\nAI engineers",
            "https://www.linkedin.com/in/person/?trk=x",
        )
        second = content_fingerprint(
            " We are hiring AI engineers ",
            "https://www.linkedin.com/in/person",
        )
        self.assertEqual(first, second)


class ParsingTests(unittest.TestCase):
    def test_parses_header_and_age(self):
        author, role, age = parse_card_header(
            "Feed post\nA Person\n• 2nd\nRecruiter\n3d •\nHiring now"
        )
        self.assertEqual(author, "A Person")
        self.assertEqual(role, "Recruiter")
        self.assertEqual(age, "3d •")
        self.assertEqual(parse_age_days(age), 3)

    def test_permalink_candidate_requires_email_and_substantial_text(self):
        self.assertTrue(
            is_permalink_candidate(
                "Hiring AI engineers in India. "
                "Please send your detailed resume and portfolio to jobs@example.com."
            )
        )
        self.assertFalse(is_permalink_candidate("Hiring now at example.com"))


class FeedProgressTests(unittest.TestCase):
    @staticmethod
    def observe_stable(progress: FeedProgress, **overrides):
        values = {
            "gained": 0,
            "at_bottom": True,
            "moved_pixels": 0,
            "final_top": 900,
            "height_before": 1000,
            "height_after": 1000,
            "tail_before": ("a", "b", "c"),
            "tail_after": ("a", "b", "c"),
            "clicked_load_more": False,
        }
        values.update(overrides)
        progress.observe(**values)

    def test_growth_resets_exhaustion_streak(self):
        progress = FeedProgress()
        self.observe_stable(progress)
        self.observe_stable(progress, gained=2, tail_after=("b", "c", "d"))
        self.assertEqual(progress.end_confirmation_count, 0)

    def test_requires_five_consecutive_stable_checks(self):
        progress = FeedProgress()
        for _ in range(4):
            self.observe_stable(progress)
        self.assertFalse(progress.exhausted(5))
        self.observe_stable(progress)
        self.assertTrue(progress.exhausted(5))

        self.observe_stable(progress, at_bottom=False)
        self.assertFalse(progress.exhausted(5))

    def test_height_growth_tail_change_and_load_more_reset_streak(self):
        progress = FeedProgress()
        self.observe_stable(progress)
        self.observe_stable(progress, height_after=1200)
        self.assertEqual(progress.end_confirmation_count, 0)
        self.observe_stable(progress)
        self.observe_stable(progress, tail_after=("x", "y", "z"))
        self.assertEqual(progress.end_confirmation_count, 0)
        self.observe_stable(progress)
        self.observe_stable(progress, clicked_load_more=True)
        self.assertEqual(progress.end_confirmation_count, 0)

    def test_repeated_scroll_into_view_bounce_still_exhausts(self):
        progress = FeedProgress()
        for _ in range(5):
            self.observe_stable(
                progress,
                moved_pixels=24.8,
                final_top=10482.4,
                height_before=11094,
                height_after=11094,
            )
        self.assertTrue(progress.exhausted(5))

    def test_changed_final_resting_position_restarts_at_one(self):
        progress = FeedProgress()
        for _ in range(3):
            self.observe_stable(progress, final_top=900)
        self.observe_stable(progress, final_top=950)
        self.assertEqual(progress.end_confirmation_count, 1)

    def test_bottom_no_growth_fail_safe_is_bounded(self):
        progress = FeedProgress()
        for index in range(10):
            self.observe_stable(
                progress,
                height_after=1000 + (index % 2) * 5,
                final_top=900 + (index % 2) * 4,
            )
        self.assertTrue(progress.stagnant(10))

        self.observe_stable(
            progress,
            gained=1,
            tail_after=("b", "c", "d"),
        )
        self.assertEqual(progress.bottom_no_growth_count, 0)


if __name__ == "__main__":
    unittest.main()
