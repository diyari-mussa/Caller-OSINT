"""Audit access and pricing claims without creating accounts or making purchases.

`store` checks every catalog record's public Google Play listing via Jina Reader.
`device` assists a human reviewer with already-installed apps on an emulator.
Neither method automatically changes the underlying catalog records.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

import build_index

ROOT = Path(__file__).resolve().parents[1]
STORE_REPORT = ROOT / "catalog" / "access_audit.yaml"
DEVICE_REPORT = ROOT / "catalog" / "access_device_audit.yaml"
TIMEOUT = 45
USER_AGENT = "CallerOSINT-AccessAudit/1.0 (public listing research)"

# Free download, a generic premium feature or an in-app purchase does not
# establish whether a phone-number search itself is free.
ACCOUNT_PATTERNS = {
    "none": [
        r"\bno\s+(?:account|sign[ -]?up|registration|login|log[ -]?in)\s+(?:is\s+)?(?:required|needed|necessary)\b",
        r"\b(?:no|without)\s+(?:an?\s+)?(?:account|sign[ -]?up|registration|login|log[ -]?in)\s+(?:required|needed|necessary)\b",
        r"\b(?:use|access|search|look\s*up)\b[^.!?\n]{0,60}\bwithout\s+(?:an?\s+)?(?:account|registration|login|sign[ -]?up)\b",
        r"\brequires?\s+no\s+(?:subscription,?\s*)?(?:and\s+)?(?:login|account|registration)\b",
    ],
    "required": [
        r"\b(?:an?\s+)?account\s+(?:is\s+)?required\s+(?:to|for)\s+(?:use|access|search|look)",
        r"\b(?:you\s+)?must\s+(?:create|register)\s+(?:an?\s+)?account\s+(?:to|before)\s+(?:use|access|search|look)",
    ],
    "optional": [r"\b(?:an?\s+)?account\s+is\s+optional\b"],
}
SEARCH_PATTERNS = {
    "free": [
        r"\bfree\s+(?:reverse\s+)?(?:phone\s+|number\s+|caller\s+id\s+)*(?:lookups?|look[ -]?ups?|search(?:es)?)\b",
        r"\b(?:reverse\s+)?(?:phone\s+|number\s+)*(?:lookups?|look[ -]?ups?|search(?:es)?)\s+(?:are|is)\s+(?:completely\s+|always\s+)?free\b",
        r"\bfree\s*:\s*(?:daily\s+)?search(?:es)?\b",
    ],
    "paid": [
        r"\b(?:subscription|payment|premium)\s+(?:is\s+)?required\s+(?:to|for)\s+(?:search|look\s*up|lookup)",
        r"\b(?:phone\s+|number\s+|reverse\s+)*(?:search(?:es)?|lookups?|look[ -]?ups?)\s+(?:requires?|require)\s+(?:a\s+)?(?:paid\s+)?(?:subscription|payment|premium)\b",
    ],
}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def snippets(description: str) -> list[str]:
    """Split listing text into short, readable excerpts without using page chrome."""
    text = re.sub(r"\*\*|__|`", "", description)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    parts = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z])", text)
    return [re.sub(r"\s+", " ", part).strip(" *•-\t") for part in parts if part.strip()]


def extract_claim(description: str, patterns: dict[str, list[str]]) -> dict:
    matches: dict[str, list[str]] = {}
    for line in snippets(description):
        for value, expressions in patterns.items():
            found = [re.search(expression, line, re.IGNORECASE) for expression in expressions]
            found = [match for match in found if match]
            if value == "free":
                found = [match for match in found if not re.search(
                    r"\b(?:no|not|without)\s+(?:any\s+)?$", line[:match.start()], re.IGNORECASE
                )]
            if found:
                start = max(0, found[0].start() - 120)
                excerpt = line[start:start + 400]
                matches.setdefault(value, [])
                if excerpt not in matches[value] and len(matches[value]) < 3:
                    matches[value].append(excerpt)
    if not matches:
        return {"value": "unknown", "evidence": []}
    return {
        "value": next(iter(matches)) if len(matches) == 1 else "conflicting",
        "evidence": [f"{value}: {line}" for value, lines in matches.items() for line in lines],
    }


def parse_listing(markdown: str) -> dict:
    """Inspect only the listing description and listing header, not reviews or Play menus."""
    match = re.search(r"(?m)^## About this app\s*$", markdown)
    if not match or "Apps on Google Play" not in markdown[:300]:
        return {"status": "unavailable", "error": "Listing description not available"}
    header = markdown[:match.start()]
    description = re.split(r"(?m)^## ", markdown[match.end():], maxsplit=1)[0]
    if not description.strip():
        return {"status": "unavailable", "error": "Listing description is empty"}
    return {
        "status": "available",
        "account": extract_claim(description, ACCOUNT_PATTERNS),
        "search": extract_claim(description, SEARCH_PATTERNS),
        "in_app_purchases": "present" if re.search(r"\bIn-app purchases\b", header, re.I) else "unknown",
        "ads": "present" if re.search(r"\bContains ads\b", header, re.I) else "unknown",
    }


def fetch_listing(record: dict, country: str) -> tuple[str, dict]:
    """Fetch a listing; an HTTP error is not proof that an app was removed."""
    package = record["package_id"]
    source = f"https://play.google.com/store/apps/details?id={package}&hl=en&gl={country}"
    reader_url = "https://r.jina.ai/" + urllib.parse.quote(source, safe=":/?=")
    request = urllib.request.Request(reader_url, headers={"User-Agent": USER_AGENT})
    last_error = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                markdown = response.read(3_000_000).decode("utf-8", errors="replace")
            result = parse_listing(markdown)
            result.update(url=source, checked_at=utc_now())
            return package, result
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:240]
            if attempt < 2:
                time.sleep(10 if getattr(exc, "code", None) == 429 else 2)
    return package, {"status": "unavailable", "url": source, "error": last_error, "checked_at": utc_now()}


def write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
    temporary.replace(path)


def audit_store(records: list[dict], country: str, workers: int, previous: dict | None = None) -> dict:
    previous = previous or {}
    if previous and (previous.get("version") != 1 or previous.get("country") != country
                     or not isinstance(previous.get("apps"), dict)):
        raise ValueError("Cannot resume: report version or country does not match")
    old_date = previous.get("checked_at", "")
    old_apps = previous.get("apps", {})
    results = {}
    todo = []
    for record in records:
        old = old_apps.get(record["package_id"], {})
        if old.get("status") == "available":
            results[record["package_id"]] = {**old, "checked_at": old.get("checked_at", old_date)}
        else:
            todo.append(record)
    print(f"Checking {len(todo)} listings; retaining {len(results)} successful checks.", flush=True)
    # Submit in batches so a rate-limited run can stop and be resumed later.
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(todo), workers):
            futures = {pool.submit(fetch_listing, record, country): record["package_id"]
                       for record in todo[offset:offset + workers]}
            rate_limited = False
            for future in concurrent.futures.as_completed(futures):
                package = futures[future]
                try:
                    _, result = future.result()
                except Exception as exc:
                    result = {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"[:240],
                              "checked_at": utc_now()}
                results[package] = result
                rate_limited |= "429" in result.get("error", "")
                print(f"{len(results)}/{len(records)} {package}: {result['status']}", flush=True)
            if rate_limited:
                print("Reader rate limit reached; remaining listings can be retried with --resume.")
                for record in todo[offset + workers:]:
                    package = record["package_id"]
                    results[package] = old_apps.get(package, {"status": "not_checked", "error": "Reader rate limit"})
                break
            time.sleep(1)
    return {
        "version": 1,
        "method": "Public Google Play listing via Jina Reader; claims are not app tests",
        "country": country,
        "checked_at": utc_now(),
        "apps": {key: results[key] for key in sorted(results)},
    }


def adb(serial: str, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["adb", "-s", serial, *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def choose(prompt: str, choices: dict[str, str]) -> str:
    while True:
        value = input(prompt).strip().lower()
        if value in choices:
            return choices[value]
        print("Choose one of:", ", ".join(repr(key) for key in choices))


def audit_device(records: list[dict], serial: str, report_path: Path) -> None:
    """Launch only preinstalled apps; never install, clear data, sign in or pay."""
    if not serial.startswith("emulator-") or not re.fullmatch(r"emulator-\d+", serial):
        raise ValueError("Only an explicitly selected Android emulator is supported")
    if report_path.resolve() == STORE_REPORT.resolve():
        raise ValueError("Device observations cannot overwrite the public listing report")
    online = adb(serial, "get-state")
    if online.returncode or online.stdout.strip() != "device":
        raise RuntimeError(f"Emulator {serial} is not online: {online.stderr.strip()}")
    installed_result = adb(serial, "shell", "pm", "list", "packages", "-3")
    if installed_result.returncode:
        raise RuntimeError("Could not list installed third-party apps")
    installed = {
        line.removeprefix("package:").strip()
        for line in installed_result.stdout.splitlines() if line.startswith("package:")
    }
    report = {"version": 1, "method": "Human-assisted emulator review", "serial": serial,
              "checked_at": utc_now(), "apps": {}}
    if report_path.exists():
        previous = yaml.safe_load(report_path.read_text(encoding="utf-8"))
        if not isinstance(previous, dict) or previous.get("version") != 1 or not isinstance(previous.get("apps"), dict):
            raise ValueError(f"Unexpected device report format: {report_path}")
        report["apps"] = previous["apps"]
    print("Review apps manually. No accounts, credentials, purchases or permissions are submitted by this script.")
    print("Install apps separately on a disposable emulator; missing apps are recorded as not tested.")
    for record in records:
        package = record["package_id"]
        print(f"\n{record['play_store_name']} ({package})")
        if package not in installed:
            report["apps"].setdefault(package, {"status": "not_installed"})
            print("Not installed; skipped.")
            continue
        selection = choose("Launch for review? [y/n/q] ", {"y": "launch", "n": "skip", "q": "quit"})
        if selection == "quit":
            break
        if selection == "skip":
            report["apps"].setdefault(package, {"status": "skipped"})
            continue
        launch = adb(serial, "shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")
        if launch.returncode or "No activities found" in (launch.stdout + launch.stderr):
            report["apps"][package] = {"status": "launch_failed", "checked_at": utc_now()}
            print("Could not launch app; recorded as untested.")
            write_yaml(report_path, report)
            continue
        print("Review the app on the emulator. Do not enter personal data or make purchases.")
        print("Only mark 'not needed' after reaching search without an account; otherwise choose unknown.")
        account = choose("Account to use/search? [r]equired [o]ptional [n]ot needed [u]nknown: ",
                         {"r": "required", "o": "optional", "n": "none", "u": "unknown"})
        search = choose("Number lookup? [f]ree [p]ayment required [u]nknown: ",
                        {"f": "free", "p": "paid", "u": "unknown"})
        report["apps"][package] = {"status": "reviewed", "account": account,
                                   "search": search, "checked_at": utc_now()}
        write_yaml(report_path, report)
    report["checked_at"] = utc_now()
    write_yaml(report_path, report)
    print(f"Saved assisted observations to {report_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    store = commands.add_parser("store", help="Audit public store listings; does not test installed apps")
    store.add_argument("--country", default="US", help="Two-letter Play Store country (default: US)")
    store.add_argument("--workers", type=int, default=2, help="Parallel requests, between 1 and 6")
    store.add_argument("--output", type=Path, default=STORE_REPORT, help="YAML report path")
    store.add_argument("--resume", action="store_true", help="Retry failed listings while preserving successes")
    device = commands.add_parser("device", help="Interactively review preinstalled apps on an emulator")
    device.add_argument("--serial", required=True, help="Explicit emulator serial, e.g. emulator-5554")
    device.add_argument("--output", type=Path, default=DEVICE_REPORT, help="Local YAML report path")
    args = parser.parse_args()
    records = build_index.load_records(build_index.load_schema())
    if args.command == "store":
        country = args.country.upper()
        if not re.fullmatch(r"[A-Z]{2}", country) or not 1 <= args.workers <= 6:
            parser.error("--country must be two letters and --workers must be 1 to 6")
        previous = {}
        if args.resume and args.output.exists():
            previous = yaml.safe_load(args.output.read_text(encoding="utf-8"))
            if not isinstance(previous, dict):
                parser.error("Cannot resume from an invalid report")
        try:
            report = audit_store(records, country, args.workers, previous)
        except ValueError as exc:
            parser.error(str(exc))
        write_yaml(args.output, report)
        available = sum(item["status"] == "available" for item in report["apps"].values())
        print(f"Saved {len(report['apps'])} listing checks ({available} available) to {args.output.resolve()}")
        return 0 if available == len(records) else 1
    if not sys.stdin.isatty():
        parser.error("device mode requires an interactive terminal and a human reviewer")
    try:
        audit_device(records, args.serial, args.output)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Device audit failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
