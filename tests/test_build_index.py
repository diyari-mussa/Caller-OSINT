"""Tests for catalog selection and generated pages."""

import sys
import unittest
from html.parser import HTMLParser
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


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.current = None
        self.row = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            self.current = {"attrs": attrs, "rows": [], "images": [], "links": []}
            self.tables.append(self.current)
        elif tag == "tr" and self.current is not None:
            self.row = []
            self.current["rows"].append(self.row)
        elif tag in {"th", "td"} and self.row is not None:
            self.row.append((tag, attrs))
        elif tag == "img" and self.current is not None:
            self.current["images"].append(attrs)
        elif tag == "a" and self.current is not None:
            self.current["links"].append(attrs)

    def handle_endtag(self, tag):
        if tag == "tr":
            self.row = None
        elif tag == "table":
            self.current = None


class TableLayoutTests(unittest.TestCase):
    def test_both_sections_have_same_columns_and_valid_links(self):
        records = [
            record("verified", icon_url="catalog/icons/example.png"),
            record("unverified", lookup_status="untested", icon_url="https://example.test/icon.png"),
        ]
        for render, prefix in ((build_index.render_readme, ""), (build_index.render_index, "../")):
            with self.subTest(render=render.__name__):
                parser = TableParser()
                parser.feed(render(records))
                self.assertEqual(len(parser.tables), 2)
                first, second = parser.tables
                self.assertEqual(first["attrs"], second["attrs"])
                self.assertEqual(first["rows"][0], second["rows"][0])
                headers = [attrs for _, attrs in first["rows"][0]]
                self.assertEqual(headers[0]["width"], "64")
                self.assertEqual(headers[1]["width"], "23%")
                self.assertEqual(headers[2]["width"], "12%")
                self.assertNotIn("width", headers[3])
                for table in parser.tables:
                    self.assertEqual([len(row) for row in table["rows"]], [4, 4])
                    self.assertEqual(table["images"][0]["width"], "64")
                    self.assertEqual(table["images"][0]["height"], "64")
                self.assertEqual(first["images"][0]["src"], prefix + "catalog/icons/example.png")
                self.assertEqual(second["images"][0]["src"], "https://example.test/icon.png")
                self.assertEqual(first["links"][0]["href"], "https://example.test/verified")
                self.assertEqual(second["links"][0]["href"], "https://example.test/unverified")

    def test_all_visible_apps_have_icons_and_local_files_exist(self):
        records = build_index.load_records(build_index.load_schema())
        visible = build_index.search_tools(records, "works") + build_index.search_tools(records, "untested")
        for item in visible:
            with self.subTest(package=item["package_id"]):
                icon = item.get("icon_url")
                self.assertTrue(icon)
                if not icon.startswith(("https://", "http://")):
                    path = build_index.ROOT / icon
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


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
