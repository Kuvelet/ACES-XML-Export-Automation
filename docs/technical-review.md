# Technical review

[main.py](../src/main.py) coordinates a single batch. The tracker date identifies the source workbook. The operator’s cutoff determines which rows qualify. The analysis date records when the batch was prepared. These dates have separate roles throughout the pipeline.

## Input contract

The private `config/config.json` follows the [configuration template](../config/config.example.json). Its `paths` section specifies `tracker_directory`, `part_type_mapping` and `brand_mapping`. The template uses generic sheet names. Keep the column labels below because the browser and report read them directly.

| Workbook | Template sheet | Required headers in row 1 |
| --- | --- | --- |
| Dated tracker | `Tracker` | `ACES Part Terminology`, `Brand Label`, `MDM Last Successful File Load` |
| Part mapping | `Part Types` | `ACES Part Terminology`, `PIM Description` |
| Brand mapping | `Brands` | `Brand Label`, `AAIA Brand ID`, `SRP5`, `Interchange` |

The tracker records the last successful load into master data management (MDM). The brand mapping supplies the website’s brand code (`AAIA Brand ID`), a required `Interchange` selection and an optional filter called `SRP5`.

[Discovery](../src/discover_latest_tracker.py) matches each filename against `tracker.file_name_regex` and parses its first capture group using `tracker.date_format`. The template accepts `Tracker_MMDDYYYY.xlsx` with exactly eight digits. A seven-digit date is ignored. An impossible eight-digit date stops the initial lookup. The latest calendar date wins, regardless of file modification time.

[Workbook inspection](../src/inspect_workbooks.py) searches the first 30 rows for headers and warns if they appear below row 1. The subsequent readers still expect the configured names on row 1.

## Transformation and validation

[Cutoff handling](../src/cutoff_date.py) accepts `--cutoff-date` or prompts for a date in `YYYY-MM-DD` form. [Filtering](../src/filter_tracker.py) records invalid dates in diagnostics and stops when `strict_date_validation` is enabled. It selects loads strictly before the cutoff, normalizes whitespace, drops blank part or brand keys and keeps the latest qualifying date per pair. A newer load outside the filter does not cancel a qualifying row.

[Mapping](../src/build_final_table.py) uses case-insensitive join keys, removes duplicate mappings, then left joins on part terminology and brand label. Two descriptions and two brand mappings can produce four rows for one pair. Exact final duplicates are removed. Unmatched keys and missing descriptions generate separate diagnostic CSVs.

[Validation](../src/validate_final_table.py) checks the seven headers above plus `Analysis Run Date` and `Selected Cutoff Date`, rejects unexpected columns, invalid dates, duplicate rows and cutoff violations, and requires exactly one analysis date and cutoff. An empty result fails this check. The browser receives the exact CSV path returned by the build.

## Submission and reporting

[Browser automation](../src/browser_automation.py) processes rows sequentially. Missing descriptions, brand labels, brand IDs or interchange values produce a failure with zero attempts. The template allows blank SRP5 values, so the browser skips that selection. Each attempt opens a fresh Chromium session.

| Event | Response |
| --- | --- |
| Failure before submission | Up to three attempts with waits of 5 and 15 seconds |
| Export click or confirmation is uncertain | Record `Export Outcome Unknown` without retrying that submission |
| Export button becomes hidden within 120 seconds | Record submission success. PIM generates the XML separately. |

The results CSV is rewritten after each row. Reruns do not skip previously submitted requests. A full batch attempts an [Outlook report](../src/send_report_email.py) even with failed rows. The email groups uncertain submissions under Failed and explains them in Notes. Any failed row or report error makes the batch exit unsuccessfully.

## Public source and offline checks

[Runtime dependencies](../requirements.txt) include pandas, openpyxl, Playwright and Windows pywin32. Live execution depends on the original portal layout, Chromium and a signed-in classic Outlook profile. The public copy replaces private identifiers and paths with generic settings and checks `PIM_LOGIN_URL`, `PIM_USERNAME` and `PIM_PASSWORD` before browser work. Full batches also require `REPORT_RECIPIENT` and `XML_EXPORT_DIRECTORY`.

The public code shares one discovery function across both lookups and preserves their different date policies. The reporting lookup skips impossible dates and reselects the newest tracker when preparing the email. A workbook arriving during processing can therefore change the reported source counts.

The browser module’s row limit still submits real requests and suppresses email for partial batches. Only the offline tests isolate both external systems.

With the [test dependencies](../requirements-dev.txt), run the [offline tests](../tests/) from the repository root. They use synthetic inputs and replace browser and email operations with test doubles.

```powershell
python -B -m pytest -p no:cacheprovider -q
```
