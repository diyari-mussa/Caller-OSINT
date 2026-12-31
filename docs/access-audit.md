# Account and pricing audit

The catalog distinguishes **historical investigator notes** from **Google Play listing claims**. Neither is a guarantee of current behavior. Requirements, pricing, results, and availability can vary by country, app version, account, and time. The script does not sign in, create accounts, provide phone numbers, upload contacts, make purchases, or submit searches.

## Public listing audit

From the repository root, install the existing dependency and run:

```text
python -m pip install -r requirements.txt
python scripts/audit_access.py store --country US --workers 2
python scripts/build_index.py
```

The audit attempts **all** YAML records, including entries excluded from the README tables. It uses Jina Reader to fetch English Google Play descriptions for the chosen two-letter country. It writes `catalog/access_audit.yaml`: each entry records status, source URL, check time, recognized account/search-cost claims with excerpts, and whether the listing mentions ads or in-app purchases. The parser only recognizes a small set of explicit English phrases; absence of a match means **unknown**, not no account or free search. Store claims are not hands-on tests. The report may contain misleading or contradictory vendor claims and requires human review. Free installation, in-app purchases, and generic premium features are not evidence that phone lookups are free or paid.

A listing fetch or parse failure is **unavailable**, not proof of removal. The command returns exit status 1 if any listing is unavailable or not checked. On a rate limit, it stops after the current batch. After waiting, retry unsuccessful entries without replacing successful results:

```text
python scripts/audit_access.py store --country US --workers 1 --resume
python scripts/build_index.py
```

`--resume` requires the same country and keeps the original check time for each retained listing. Omit `--resume` for a fresh audit. Use `--output` to save a separate report; only `catalog/access_audit.yaml` is used to generate the tables. Search excerpts and failure reasons are in the report, including for apps not shown in the tables.

## Assisted emulator review

The public listing does **not** prove whether a usable number search requires registration or payment. For hands-on review, use a disposable Android emulator without personal contacts or credentials. Install each app separately from an authorized source, observe its terms and regional availability, and start an interactive terminal:

```text
adb devices -l
python scripts/audit_access.py device --serial emulator-5554
```

Replace the serial with the explicitly selected, running emulator. The script only launches already-installed apps after confirmation, then asks a human reviewer to classify account and lookup access. It records missing, skipped, or failed apps as untested. It never installs or removes apps, resets data, fills fields, creates accounts, buys subscriptions, or grants permissions. Reviewers should not enter real phone numbers, payment details, credentials, or private data. Human input can be wrong, and apps may change.

Device observations are saved locally in the ignored `catalog/access_device_audit.yaml`; they are **not automatically promoted** to catalog fields or displayed in the README. To publish a verified observation, review it and update the corresponding `catalog/tools/<package_id>.yaml` manually, including dated investigator evidence, then regenerate the tables. Do not label registration or free searches as verified without actually reaching and checking the relevant feature.
