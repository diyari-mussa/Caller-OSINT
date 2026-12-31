"""Validate catalog records and regenerate catalog/INDEX.md."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schema" / "tool.schema.json"
TOOLS_DIR = ROOT / "catalog" / "tools"
INDEX_PATH = ROOT / "catalog" / "INDEX.md"
README_PATH = ROOT / "README.md"
ACCESS_AUDIT_PATH = ROOT / "catalog" / "access_audit.yaml"


def load_access_audit() -> dict:
    if not ACCESS_AUDIT_PATH.exists():
        return {}
    report = yaml.safe_load(ACCESS_AUDIT_PATH.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("version") != 1 or not isinstance(report.get("apps"), dict):
        raise ValueError(f"Invalid access audit: {ACCESS_AUDIT_PATH}")
    return report


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def expect_type(value, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return False


def validate_node(value, schema: dict, path: str, errors: list[str]) -> None:
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is outside {schema['enum']}")
        return
    expected = schema.get("type")
    if isinstance(expected, list):
        if not any(expect_type(value, item) for item in expected):
            errors.append(f"{path}: expected {' or '.join(expected)}")
        return
    if expected and not expect_type(value, expected):
        errors.append(f"{path}: expected {expected}")
        return
    if expected == "string":
        minimum = schema.get("minLength")
        if minimum is not None and len(value) < minimum:
            errors.append(f"{path}: shorter than {minimum}")
        pattern = schema.get("pattern")
        if pattern:
            import re

            if re.fullmatch(pattern, value) is None:
                errors.append(f"{path}: does not match {pattern}")
    if expected == "integer" or expected == "number":
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
    if expected == "array":
        minimum = schema.get("minItems")
        if minimum is not None and len(value) < minimum:
            errors.append(f"{path}: fewer than {minimum} items")
        if schema.get("uniqueItems") and len(value) != len(set(map(repr, value))):
            errors.append(f"{path}: duplicate items")
        item_schema = schema.get("items")
        if item_schema:
            for index, item in enumerate(value):
                validate_node(item, item_schema, f"{path}[{index}]", errors)
    if expected == "object":
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(properties))
            for key in extra:
                errors.append(f"{path}.{key}: unexpected field")
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: missing")
        for key, item in value.items():
            if key in properties:
                validate_node(item, properties[key], f"{path}.{key}", errors)


def validate_record(record: dict, schema: dict, filename: str) -> list[str]:
    errors: list[str] = []
    validate_node(record, schema, filename, errors)
    package_id = record.get("package_id")
    if package_id and Path(filename).stem != package_id:
        errors.append(f"{filename}: file name must match package_id {package_id}")
    registration = record.get("registration")
    if isinstance(registration, list) and "none" in registration and len(registration) > 1:
        errors.append(f"{filename}: registration 'none' cannot be combined with other methods")
    return errors


def load_records(schema: dict) -> list[dict]:
    paths = sorted(TOOLS_DIR.glob("*.yaml"))
    if not paths:
        raise SystemExit(f"No records in {TOOLS_DIR}")
    records = []
    errors: list[str] = []
    seen: set[str] = set()
    for path in paths:
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            errors.append(f"{path.name}: record must be a mapping")
            continue
        errors.extend(validate_record(record, schema, path.name))
        package_id = record.get("package_id")
        if isinstance(package_id, str):
            if package_id in seen:
                errors.append(f"{path.name}: duplicate package_id")
            seen.add(package_id)
        records.append(record)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        raise SystemExit(1)
    return records


def display_name(record: dict, name_counts: Counter) -> str:
    title = record["play_store_name"]
    installed = record["installed_name"]
    if name_counts[title] > 1 and installed != title:
        return f"{title} ({installed})"
    return title


def html_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def access_summary(record: dict, audit: dict) -> str:
    """Keep historical observations and automated listing claims distinct."""
    origin = "historical notes" if record.get("source") == "manual_spreadsheet" else "earlier listing"
    date = record.get("reviewed_at") or record.get("snapshot_date", "")
    source = f"{origin}, {date}" if date else origin
    accounts = {"required": "Account required", "optional": "Account optional", "none": "No account required"}
    searches = {"yes": "Paid search required", "no": "Free search available"}
    account = accounts.get(record.get("account_required"))
    search = searches.get(record.get("premium_required_for_search"))
    if origin == "earlier listing":
        account = {"required": "Account required (claimed)", "optional": "Account optional (claimed)",
                   "none": "No account required (claimed)"}.get(record.get("account_required"))
        search = {"yes": "Paid search required (claimed)", "no": "Free search advertised"}.get(
            record.get("premium_required_for_search")
        )
    account_parts = [f"{account} ({source})"] if account else []
    registration = record.get("registration", [])
    if account == "Account required" and registration:
        labels = {"phone_sms": "phone + SMS", "phone_unverified": "phone", "email": "email",
                  "google": "Google", "facebook": "Facebook", "username": "username"}
        methods = [labels[item] for item in registration if item in labels]
        if methods:
            account_parts.append("Registration: " + ", ".join(methods))
    search_parts = [f"{search} ({source})"] if search else []
    listing = audit.get("apps", {}).get(record.get("package_id"), {})
    if listing.get("status") == "available":
        listing_date = listing.get("checked_at") or audit.get("checked_at", "")
        listing_source = f"listing, {listing_date[:10]}, {audit.get('country', '?')}"
        listed_account = {"none": "No account required", "optional": "Account optional",
                          "required": "Account required", "conflicting": "Conflicting account claims"}
        listed_search = {"free": "Free search advertised", "paid": "Paid search advertised",
                         "conflicting": "Conflicting search-price claims"}
        account_claim = listed_account.get(listing.get("account", {}).get("value"))
        search_claim = listed_search.get(listing.get("search", {}).get("value"))
        if account_claim:
            account_parts.append(f"{account_claim} ({listing_source})")
        if search_claim:
            search_parts.append(f"{search_claim} ({listing_source})")
    parts = account_parts or ["Account: unknown"]
    parts += search_parts or ["Search cost: unknown"]
    model = record.get("price_model")
    if model and model != "unknown":
        parts.append(f"App pricing: {model} ({source})")
    if listing.get("in_app_purchases") == "present":
        parts.append("In-app purchases advertised")
    if record.get("contacts_upload") in {"required", "optional"}:
        parts.append(f"Contact upload {record['contacts_upload']} ({source})")
    return "; ".join(parts)


def tool_table(records: list[dict], audit: dict | None = None, icon_prefix: str = "") -> str:
    audit = audit or {}
    name_counts = Counter(record["play_store_name"] for record in records)
    ordered = sorted(records, key=lambda item: display_name(item, name_counts).casefold())
    rows = []
    for record in ordered:
        icon = record.get("icon_url")
        if icon and not icon.startswith(("https://", "http://")):
            icon = icon_prefix + icon
        icon_html = (
            f'<img src="{html_text(icon)}" alt="" width="64" height="64">'
            if icon
            else ""
        )
        name = html_text(display_name(record, name_counts))
        url = html_text(record["play_store_url"])
        access = html_text(access_summary(record, audit))
        rows.append(
            "<tr>"
            f'<td width="64" align="center">{icon_html}</td>'
            f'<td width="23%" align="left">{name}</td>'
            f'<td width="12%" align="left"><a href="{url}">Google Play</a></td>'
            f'<td align="left">{access}</td>'
            "</tr>"
        )
    return "\n".join(
        [
            '<table width="100%">',
            "<thead>",
            "<tr>",
            '<th width="64"></th>',
            '<th width="23%" align="left">App Name</th>',
            '<th width="12%" align="left">URL</th>',
            '<th align="left">Account &amp; pricing</th>',
            "</tr>",
            "</thead>",
            "<tbody>",
            *rows,
            "</tbody>",
            "</table>",
        ]
    )


def search_tools(records: list[dict], lookup_status: str) -> list[dict]:
    """Select manual phone searches, excluding rejected or known-bad records."""
    return [
        record
        for record in records
        if record["status"] != "rejected"
        and record["lookup_status"] == lookup_status
        and record["lookup_mode"] in {"manual_search", "both"}
        and "phone_number" in record["inputs"]
        and (lookup_status != "untested" or "caller_name" in record["outputs"])
    ]


def render_catalog(records: list[dict], tools_link: str, audit: dict | None = None) -> str:
    if audit is None:
        audit = load_access_audit()
    audit_link = "catalog/access_audit.yaml" if tools_link == "catalog/tools/" else "access_audit.yaml"
    icon_prefix = "" if tools_link == "catalog/tools/" else "../"
    lines = [
        "# Caller OSINT",
        "",
        "Caller-ID and reverse-phone apps for OSINT investigators.",
        "",
        "## Mobile tools",
        "",
        "The first table contains historical tests of phone-number search; those notes do not "
        "always confirm that a name was returned. The second table contains apps whose store "
        "listings advertise number-to-name search but which have not been tested.",
        "Results can be missing, outdated or incorrect, and coverage, registration and pricing "
        "vary. A returned name is not proof of identity. Review each app's privacy policy and "
        "contact-sharing requirements before use.",
        "",
        "Account and pricing details distinguish historical notes from automated store-listing "
        "claims. Store claims are not app tests; a free download or in-app purchases do not "
        "establish the cost of a search. Unknown means not established. "
        f"See the [listing audit]({audit_link}) for dates, evidence and failed checks.",
        "",
        f"Known non-working or unsuitable apps remain in [`{tools_link}`]({tools_link}) "
        "but are excluded from these tables. See individual records for evidence and privacy notes.",
        "",
        "### Previously tested for number search",
        "",
        tool_table(search_tools(records, "works"), audit, icon_prefix),
        "",
        "### Advertised number-to-name search (untested)",
        "",
        tool_table(search_tools(records, "untested"), audit, icon_prefix),
        "",
    ]
    return "\n".join(lines)


def render_index(records: list[dict]) -> str:
    return render_catalog(records, "tools/")


def render_readme(records: list[dict]) -> str:
    return render_catalog(records, "catalog/tools/") + (
        "\nAfter editing a record, run `python scripts/build_index.py`. "
        "See [`docs/access-audit.md`](docs/access-audit.md) for the listing audit "
        "and assisted emulator review.\n"
    )


def main() -> None:
    schema = load_schema()
    records = load_records(schema)
    INDEX_PATH.write_text(render_index(records), encoding="utf-8")
    README_PATH.write_text(render_readme(records), encoding="utf-8")
    print(f"Validated {len(records)} records and wrote the GitHub pages")


if __name__ == "__main__":
    main()
