"""Tests for catalog selection and generated pages."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_index


def record(package_id, lookup_status="works", lookup_mode="manual_search", **changes):
    item = {
        "package_id": package_id,
        "play_store_name": package_id,
        "installed_name": package_id,
        "play_store_url": f"https://example.test/{package_id}",
        "status": "approved",
        "lookup_status": lookup_status,
        "lookup_mode": lookup_mode,
        "inputs": ["phone_number"],
        "outputs": ["caller_name"],
    }
    item.update(changes)
    return item


class SearchToolsTests(unittest.TestCase):
    def test_selects_manual_and_incoming_plus_manual_search(self):
        records = [
            record("manual"),
            record("both", lookup_mode="both"),
            record("incoming", lookup_mode="incoming_call_only"),
            record("no_phone", inputs=["person_name"]),
            record("rejected", status="rejected"),
            record("unverified", lookup_status="untested", status="proposed"),
            record("spam_only", lookup_status="untested", outputs=["spam_score"]),
        ]
        self.assertEqual(
            [item["package_id"] for item in build_index.search_tools(records, "works")],
            ["manual", "both"],
        )
        self.assertEqual(
            [item["package_id"] for item in build_index.search_tools(records, "untested")],
            ["unverified"],
        )

    def test_generated_pages_separate_untested_and_hide_known_bad(self):
        records = [
            record("verified"),
            record("unverified", lookup_status="untested", status="proposed"),
            record("broken", lookup_status="broken"),
            record("fake", lookup_status="fake_or_random"),
            record("no_lookup", lookup_status="no_reverse_lookup"),
        ]
        for render, link in (
            (build_index.render_readme, "catalog/tools/"),
            (build_index.render_index, "tools/"),
        ):
            with self.subTest(render=render.__name__):
                page = render(records)
                tested, untested = page.split("### Advertised number-to-name search (untested)")
                self.assertIn(">verified<", tested)
                self.assertNotIn(">unverified<", tested)
                self.assertIn(">unverified<", untested)
                self.assertNotIn(">verified<", untested)
                for excluded in ("broken", "fake", "no_lookup"):
                    self.assertNotIn(f">{excluded}<", page)
                self.assertIn(f"]({link})", page)
                self.assertIn("not proof of identity", page)


class GeneratedCatalogTests(unittest.TestCase):
    def test_checked_in_pages_match_validated_records(self):
        records = build_index.load_records(build_index.load_schema())
        self.assertEqual(
            build_index.README_PATH.read_text(encoding="utf-8"),
            build_index.render_readme(records),
        )
        self.assertEqual(
            build_index.INDEX_PATH.read_text(encoding="utf-8"),
            build_index.render_index(records),
        )


if __name__ == "__main__":
    unittest.main()
