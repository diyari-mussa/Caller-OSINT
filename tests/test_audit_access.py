"""Conservative listing parsing and device-safety tests."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import audit_access
import build_index


def listing(description, header="Install"):
    return f"Title: Example - Apps on Google Play\n{header}\n## About this app\n\n{description}\n\n## Reviews\nNo account required.\n"


class ListingTests(unittest.TestCase):
    def test_explicit_claims_are_source_attributed(self):
        result = audit_access.parse_listing(listing(
            "No account required. Free reverse phone lookup is available.",
            "Contains ads In-app purchases",
        ))
        self.assertEqual(result["account"]["value"], "none")
        self.assertEqual(result["search"]["value"], "free")
        self.assertEqual(result["in_app_purchases"], "present")
        self.assertIn("No account required", result["account"]["evidence"][0])

    def test_store_chrome_and_reviews_do_not_count(self):
        result = audit_access.parse_listing(listing("Identify callers.", "Sign in with Google. Install free."))
        self.assertEqual(result["account"]["value"], "unknown")
        self.assertEqual(result["search"]["value"], "unknown")

    def test_in_app_purchase_does_not_mean_paid_search(self):
        result = audit_access.parse_listing(listing("Free app. Premium themes.", "In-app purchases"))
        self.assertEqual(result["search"]["value"], "unknown")
        self.assertEqual(result["in_app_purchases"], "present")

    def test_negated_free_lookup_is_not_advertised_as_free(self):
        result = audit_access.parse_listing(listing("No free phone lookup is available."))
        self.assertEqual(result["search"]["value"], "unknown")

    def test_without_account_notification_does_not_mean_no_login(self):
        result = audit_access.parse_listing(listing("Without account notifications you may miss updates."))
        self.assertEqual(result["account"]["value"], "unknown")

    def test_conflicting_claims_are_not_silently_resolved(self):
        result = audit_access.parse_listing(listing(
            "No account required. An account is required to use this app."
        ))
        self.assertEqual(result["account"]["value"], "conflicting")

    def test_unavailable_listing_is_not_marked_removed(self):
        result = audit_access.parse_listing("404 - this item was not found")
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("account", result)

    def test_resume_preserves_successes_and_retries_failed(self):
        records = [{"package_id": "old"}, {"package_id": "retry"}]
        previous = {"version": 1, "country": "US", "checked_at": "2026-01-01T00:00:00+00:00",
                    "apps": {"old": {"status": "available"}, "retry": {"status": "unavailable"}}}
        with mock.patch.object(audit_access, "fetch_listing", return_value=("retry", {"status": "available"})) as fetch:
            report = audit_access.audit_store(records, "US", 1, previous)
        fetch.assert_called_once_with(records[1], "US")
        self.assertEqual(report["apps"]["old"]["checked_at"], previous["checked_at"])
        self.assertEqual(report["apps"]["retry"]["status"], "available")

    def test_resume_rejects_country_mismatch(self):
        with self.assertRaises(ValueError):
            audit_access.audit_store([], "US", 1, {"version": 1, "country": "GB", "apps": {}})

    def test_rate_limit_stops_submitting_and_keeps_remaining_unknown(self):
        records = [{"package_id": "one"}, {"package_id": "two"}]
        with mock.patch.object(audit_access, "fetch_listing", return_value=(
            "one", {"status": "unavailable", "error": "HTTP 429"}
        )) as fetch:
            report = audit_access.audit_store(records, "US", 1)
        fetch.assert_called_once_with(records[0], "US")
        self.assertEqual(report["apps"]["two"]["status"], "not_checked")

    def test_device_mode_rejects_physical_device_before_adb(self):
        with mock.patch.object(audit_access, "adb") as call:
            with self.assertRaises(ValueError):
                audit_access.audit_device([], "physical-device", Path("ignored"))
            call.assert_not_called()

    def test_device_mode_does_not_overwrite_store_audit(self):
        with mock.patch.object(audit_access, "adb") as call:
            with self.assertRaises(ValueError):
                audit_access.audit_device([], "emulator-5554", audit_access.STORE_REPORT)
            call.assert_not_called()

    def test_device_offline_is_not_marked_as_reviewed(self):
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="offline")
        with mock.patch.object(audit_access, "adb", return_value=failed):
            with self.assertRaises(RuntimeError):
                audit_access.audit_device([], "emulator-5554", Path("ignored"))

    def test_device_review_records_answers_without_installing_or_paying(self):
        import yaml
        results = [subprocess.CompletedProcess([], 0, stdout="device\n", stderr=""),
                   subprocess.CompletedProcess([], 0, stdout="package:com.example.app\n", stderr=""),
                   subprocess.CompletedProcess([], 0, stdout="Events injected: 1", stderr="")]
        records = [{"package_id": "com.example.app", "play_store_name": "Example"},
                   {"package_id": "missing.app", "play_store_name": "Missing"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.yaml"
            with mock.patch.object(audit_access, "adb", side_effect=results) as commands, \
                 mock.patch("builtins.input", side_effect=["y", "r", "u"]):
                audit_access.audit_device(records, "emulator-5554", path)
            report = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(report["apps"]["com.example.app"]["account"], "required")
        self.assertEqual(report["apps"]["com.example.app"]["search"], "unknown")
        self.assertEqual(report["apps"]["missing.app"]["status"], "not_installed")
        self.assertEqual(commands.call_count, 3)
        self.assertEqual(commands.call_args_list[-1].args[1:3], ("shell", "monkey"))


class SummaryTests(unittest.TestCase):
    def test_historical_and_listing_claims_remain_distinct(self):
        record = {"package_id": "example", "source": "manual_spreadsheet", "reviewed_at": "2026-01-01",
                  "account_required": "required", "premium_required_for_search": "unknown", "price_model": "unknown"}
        audit = {"checked_at": "2026-12-31T00:00:00+00:00", "country": "US", "apps": {
            "example": {"status": "available", "account": {"value": "none"},
                        "search": {"value": "free"}, "in_app_purchases": "present"}}}
        text = build_index.access_summary(record, audit)
        self.assertIn("Account required (historical notes, 2026-01-01)", text)
        self.assertIn("No account required (listing, 2026-12-31, US)", text)
        self.assertIn("Free search advertised", text)
        self.assertIn("In-app purchases advertised", text)

    def test_html_escapes_access_values(self):
        record = {"package_id": "example", "play_store_name": "Example", "installed_name": "Example",
                  "play_store_url": "https://example.test/", "source": "manual_spreadsheet",
                  "reviewed_at": "2026-01-01", "account_required": "required",
                  "registration": ["phone_sms"], "premium_required_for_search": "unknown",
                  "price_model": "unknown"}
        table = build_index.tool_table([record])
        self.assertIn("Account &amp; pricing", table)
        self.assertIn("Registration: phone + SMS", table)
        self.assertIn("Search cost: unknown", table)

    def test_missing_evidence_remains_unknown(self):
        record = {"package_id": "example", "source": "discovery", "account_required": "unknown",
                  "premium_required_for_search": "unknown", "price_model": "unknown"}
        text = build_index.access_summary(record, {})
        self.assertIn("Account: unknown", text)
        self.assertIn("Search cost: unknown", text)


if __name__ == "__main__":
    unittest.main()
