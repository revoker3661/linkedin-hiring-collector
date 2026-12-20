import tempfile
import unittest
from pathlib import Path

from linkedin_profile_exporter.collect_profiles import (
    build_people_search_url,
    canonical_profile_url,
    load_queries,
    profile_key,
)


class ProfileExporterHelpersTests(unittest.TestCase):
    def test_people_search_url_encodes_query(self):
        url = build_people_search_url("AI Engineer India")
        self.assertIn("search/results/people/", url)
        self.assertIn("AI%20Engineer%20India", url)

    def test_canonical_profile_url_rejects_non_profile_pages(self):
        self.assertEqual(
            canonical_profile_url("https://www.linkedin.com/in/example/?trk=abc"),
            "https://www.linkedin.com/in/example",
        )
        self.assertEqual(
            canonical_profile_url("https://www.linkedin.com/company/example"),
            "",
        )

    def test_profile_key_is_stable_for_same_profile(self):
        first = profile_key("https://www.linkedin.com/in/example/?trk=a")
        second = profile_key("https://www.linkedin.com/in/example")
        self.assertEqual(first, second)

    def test_query_file_ignores_comments_and_blank_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queries.txt"
            path.write_text(
                "# disabled\n\nAI Engineer India\nData Scientist Pune\n",
                encoding="utf-8",
            )
            self.assertEqual(
                load_queries(path),
                ["AI Engineer India", "Data Scientist Pune"],
            )


if __name__ == "__main__":
    unittest.main()
