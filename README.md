# Parts Catalog Export Automation

**This Python workflow turns a parts catalog spreadsheet into a batch of export requests and emails the outcome of each one.** An analyst chooses a cutoff date. The program finds records last loaded before that date, looks up the settings each export needs and submits the requests through the existing catalog website.

In one saved run, **37 part type and brand combinations led to 44 requests**. The browser recorded 43 successful submissions, including one that needed a retry. The report identified the remaining request and the step where it failed.

![Replay showing the cutoff filter, one part type matching two catalog descriptions, a successful retry and one failed request in the email report.](assets/workflow.gif)

*Edited replay of a saved run. The tables show selected rows and columns with names replaced and load dates reduced to years. The log excerpts are time compressed. The final view uses the project's email template with the saved results. No new exports or emails were sent to make this walkthrough.*

## The business problem

An automotive parts catalog tells customers which parts fit their vehicles. The team tracked when catalog data was last loaded in Excel. The website that creates export files used different names and settings for those same parts.

That made a list of older records only the starting point. One part type could correspond to several descriptions on the website. Selecting only the first match would leave out requests. Repeating a request after an uncertain submission could create a duplicate. The analyst also needed to know which records still required attention after the batch finished.

## What I built

I connected the Excel tracker and two mapping workbooks to the existing product information management (PIM) website. The workflow produces a validated request list, a results file with one entry per request and an Outlook email with a summary and failure notes.

The website generates files using the [Aftermarket Catalog Exchange Standard (ACES)](https://www.autocare.org/aces), an industry standard for describing which parts fit which vehicles. These files use **Extensible Markup Language (XML)** to organize the data for exchange between systems.

## How it works

1. **Choose the records.** The program finds the newest tracker by the date in its filename. It checks the workbooks, selects successful loads strictly before the cutoff and keeps the latest qualifying load for each part type and brand.
2. **Prepare every match.** One workbook translates part types into the descriptions used by the website. The other supplies the brand code and export settings. The program keeps distinct matches, removes exact duplicates and records missing mappings for review.
3. **Validate the batch.** It checks the columns, dates, duplicates and cutoff rule before opening a browser. A structural error stops the batch. A request missing a required selection gets its own failure record so other rows can continue.
4. **Submit and recover.** Playwright opens a fresh browser for each attempt, selects the matching description, brand and regions, and requests the export. A failure before submission can be retried twice. If the Export click might already have reached the website, the program records an uncertain outcome and stops retrying that row.
5. **Report the outcome.** After each row, the program saves the status, attempt count and diagnostic details. At the end of a full batch it sends a report even if individual requests failed.

## Technologies and system design

```mermaid
flowchart TD
    A[Excel tracker and cutoff date] --> B[Select qualifying pairs]
    B --> C[Build request list]
    D[Part and brand mappings] --> C
    C --> E{Batch valid?}
    E -->|No| F[Stop and log the issue]
    E -->|Yes| G[Process each request]
    G --> H[Save each outcome]
    H --> I[Email the batch report]
```

| Technology | Role |
| --- | --- |
| Python, pandas and openpyxl | Read Excel workbooks, apply the cutoff, join mappings and validate rows |
| Playwright and Chromium | Operate the existing website and observe the export dialog |
| Comma-separated values (CSV) files and logs | Preserve the request list, results and diagnostics for review |
| pywin32 and classic Outlook | Send a formatted email through the signed-in Windows profile |

## My contribution

I defined the selection rules, identified the fields that connect the three workbooks and specified how to handle multiple matches and missing settings. I recorded the website actions with Playwright and used AI coding assistance to develop and refine the Python implementation.

I tested successive versions on Windows, traced a failure to invalid characters in report names and chose the closing of the export dialog as the signal for a successful submission. I also replaced the original six-month lookback with a cutoff the analyst can choose and specified what the email should show when a request fails.

The team already had the workbooks, catalog website and Outlook environment. My work connected those systems and defined how the automation handles and reports exceptions.

## Results and practical value

On August 11, 2026, the workflow evaluated **690 tracker rows** using a January 1, 2026 cutoff. The 37 qualifying pairs illustrate why keeping every match mattered.

| Matching descriptions per pair | Pairs | Requests |
| --- | ---: | ---: |
| One | 35 | 35 |
| Two | 1 | 2 |
| Seven | 1 | 7 |
| **Total** | **37** | **44** |

In the replay, **Part type 15** and **Brand C** map to two descriptions. The second request, row 17, failed during selection and succeeded on its next attempt. Row 27 failed at the same step on all three attempts. The other 42 requests succeeded on the first attempt.

The run sent the report and returned a failure status, preserving the exception for follow-up. An analyst could see which selection failed without reading the entire log.

[View the retry log](assets/retry-log.png) · [View the report excerpt](assets/submission-report.png)

## Current scope

**Success means the export dialog closed after the click.** File generation happens separately inside the catalog system. This workflow does not verify file delivery or contents. The results file distinguishes uncertain submissions from known failures, and the email explains them in the notes.

The workflow runs on demand. It saves progress after each row but does not automatically resume a previous batch or prevent duplicates across separate runs. Live operation requires authorized access to the workbooks, website and classic Outlook.

## Technical review

The [technical review](docs/technical-review.md) covers the input contract, date handling, matching rules, retry policy, reporting limits and offline tests. The public source uses generic configuration and excludes credentials, internal addresses, workbooks and raw run artifacts.

| Review area | Implementation |
| --- | --- |
| Orchestration and inputs | [Pipeline](src/main.py) · [Tracker discovery](src/discover_latest_tracker.py) · [Workbook checks](src/inspect_workbooks.py) |
| Data preparation | [Cutoff selection](src/cutoff_date.py) · [Filtering](src/filter_tracker.py) · [Mapping](src/build_final_table.py) · [Validation](src/validate_final_table.py) |
| Submission and reporting | [Browser workflow](src/browser_automation.py) · [Outlook report](src/send_report_email.py) |
| Offline verification | [Transformation tests](tests/test_transformations.py) · [Batch policy tests](tests/test_batch_policy.py) · [Pipeline tests](tests/test_pipeline.py) |
