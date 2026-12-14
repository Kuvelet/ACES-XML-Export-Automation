import html
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

from cutoff_date import CUTOFF_DATE_COLUMN
from discover_latest_tracker import discover_latest_tracker, load_config


LOAD_DATE_COLUMN = "MDM Last Successful File Load"
ACES_COLUMN = "ACES Part Terminology"
BRAND_COLUMN = "Brand Label"
ANALYSIS_RUN_DATE_COLUMN = "Analysis Run Date"

EMAIL_TABLE_COLUMNS = [
    "ACES Part Terminology",
    "PIM Description",
    "Brand Label",
    LOAD_DATE_COLUMN,
    ANALYSIS_RUN_DATE_COLUMN,
    CUTOFF_DATE_COLUMN,
    "AAIA Brand ID",
    "SRP5",
    "Interchange",
    "Status",
    "Notes",
]


def calculate_tracker_counts(
    tracker_path: Path,
    cutoff_date: pd.Timestamp,
    sheet_name: str,
) -> tuple[int, int, pd.Timestamp]:
    """Calculate total rows and rows earlier than the selected cutoff."""
    tracker_data = pd.read_excel(
        tracker_path,
        sheet_name=sheet_name,
        usecols=[LOAD_DATE_COLUMN, ACES_COLUMN, BRAND_COLUMN],
        engine="openpyxl",
    )

    missing_columns = [
        column
        for column in [LOAD_DATE_COLUMN, ACES_COLUMN, BRAND_COLUMN]
        if column not in tracker_data.columns
    ]
    if missing_columns:
        raise ValueError(
            "The tracker workbook is missing required columns: "
            f"{missing_columns}"
        )

    load_dates = pd.to_datetime(
        tracker_data[LOAD_DATE_COLUMN],
        errors="raise",
    )
    total_count = len(tracker_data)
    before_cutoff_count = int(
        (load_dates < cutoff_date).sum()
    )

    return total_count, before_cutoff_count, cutoff_date


def load_browser_results(results_path: Path) -> pd.DataFrame:
    """Read and validate the completed browser-results CSV."""
    if not results_path.is_file():
        raise FileNotFoundError(
            f"Browser results CSV was not found: {results_path}"
        )

    results = pd.read_csv(
        results_path,
        dtype="string",
        keep_default_na=False,
    )

    missing_columns = [
        column
        for column in EMAIL_TABLE_COLUMNS
        if column not in results.columns
    ]
    if missing_columns:
        raise ValueError(
            "The browser results CSV is missing required columns: "
            f"{missing_columns}"
        )

    if results.empty:
        raise ValueError("The browser results CSV contains no rows.")

    return results


def build_results_table(results: pd.DataFrame) -> str:
    """Build the HTML results table."""
    headers = [
        "ACES Part Terminology",
        "PIM Description",
        "Brand Name",
        "MDM Last Successful File Load",
        "Analysis Run Date",
        "Selected Cutoff Date",
        "AAIA Brand ID",
        "SRP5",
        "Interchange",
        "ACES XML Export Status",
        "Notes",
    ]

    header_html = "".join(
        (
            '<th style="background:#1f4e78;color:#ffffff;'
            "border:1px solid #b7c9d6;padding:8px;text-align:left;"
            'font-family:Arial,sans-serif;font-size:12px;">'
            f"{html.escape(header)}</th>"
        )
        for header in headers
    )

    body_rows: list[str] = []
    for _, row in results.iterrows():
        status = str(row["Status"]).strip()
        normalized_status = status.casefold()

        if normalized_status == "success":
            displayed_status = "Successful"
            status_color = "#107c10"
        else:
            displayed_status = "Failed"
            status_color = "#c00000"

        values = [
            row["ACES Part Terminology"],
            row["PIM Description"],
            row["Brand Label"],
            row[LOAD_DATE_COLUMN],
            row[ANALYSIS_RUN_DATE_COLUMN],
            row[CUTOFF_DATE_COLUMN],
            row["AAIA Brand ID"],
            row["SRP5"],
            row["Interchange"],
        ]

        cells = "".join(
            (
                '<td style="border:1px solid #d9e2f3;padding:7px;'
                'font-family:Arial,sans-serif;font-size:12px;">'
                f"{html.escape(str(value))}</td>"
            )
            for value in values
        )
        cells += (
            '<td style="border:1px solid #d9e2f3;padding:7px;'
            "font-family:Arial,sans-serif;font-size:12px;font-weight:bold;"
            f'color:{status_color};">{displayed_status}</td>'
        )
        cells += (
            '<td style="border:1px solid #d9e2f3;padding:7px;'
            'font-family:Arial,sans-serif;font-size:12px;">'
            f"{html.escape(str(row['Notes']))}</td>"
        )
        body_rows.append(f"<tr>{cells}</tr>")

    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" '
        'style="border-collapse:collapse;width:100%;max-width:1400px;">'
        f"<thead><tr>{header_html}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
    )


def build_email_html(
    tracker_path: Path,
    run_datetime: datetime,
    cutoff_date: pd.Timestamp,
    total_count: int,
    before_cutoff_count: int,
    results: pd.DataFrame,
) -> str:
    """Build the approved HTML email body."""
    run_date_text = (
        f"{run_datetime.strftime('%B')} "
        f"{run_datetime.day}, {run_datetime.year}"
    )
    cutoff_date_text = (
        f"{cutoff_date.strftime('%B')} "
        f"{cutoff_date.day}, {cutoff_date.year}"
    )

    unique_pair_count = len(
        results[
            [
                ACES_COLUMN,
                BRAND_COLUMN,
            ]
        ].drop_duplicates()
    )
    final_export_row_count = len(results)

    results_table = build_results_table(results)

    return f"""
    <html>
      <body style="font-family:Arial,sans-serif;color:#222222;font-size:14px;">
        <p><strong>This is an automatically generated email.</strong></p>

        <p>
          The analysis used the tracker with the latest report date in its filename.
        </p>

        <p style="font-family:Consolas,monospace;background:#f3f6f9;"
           >{html.escape(str(tracker_path))}</p>

        <p>
          The selected workbook contains <strong>{total_count:,} ACES
          description and brand records</strong> in total. Among these
          <strong>{total_count:,} records</strong>,
          <strong>{before_cutoff_count:,}</strong> had an
          <strong>MDM Last Successful File Load</strong> earlier than the
          selected cutoff date of <strong>{cutoff_date_text}</strong>.
          The analysis was run on <strong>{run_date_text}</strong>.
          Those qualifying records resulted in
          <strong>{unique_pair_count:,} unique ACES description and brand
          pairs</strong>. After all matching PIM descriptions were included,
          those pairs expanded to
          <strong>{final_export_row_count:,} final PIM automation rows</strong>.
          Their corresponding XML export statuses are shown below.
        </p>

        <p>
          Once PIM processing is complete, the generated XML exports can be
          found in:
        </p>

        <p style="font-family:Consolas,monospace;background:#f3f6f9;"
           >{html.escape(os.environ["XML_EXPORT_DIRECTORY"])}</p>

        <h2 style="color:#1f4e78;font-size:18px;margin-top:24px;">
          XML Export Results
        </h2>

        {results_table}

        <p style="margin-top:22px;">
          Thank you.
        </p>
      </body>
    </html>
    """


def send_outlook_email(subject: str, body_html: str) -> None:
    """Send an HTML email through the signed-in classic Outlook profile."""
    try:
        import win32com.client
    except ImportError as error:
        raise RuntimeError(
            "The pywin32 package is required. Install it with: "
            "python -m pip install pywin32"
        ) from error

    outlook = win32com.client.Dispatch("Outlook.Application")
    message = outlook.CreateItem(0)
    message.To = os.environ["REPORT_RECIPIENT"]
    message.Subject = subject
    message.HTMLBody = body_html
    message.Send()


def send_automation_report(
    results_path: Path,
    run_datetime: datetime,
) -> None:
    """Build and send the completed batch report."""
    results = load_browser_results(results_path)

    parsed_analysis_dates = pd.to_datetime(
        results[ANALYSIS_RUN_DATE_COLUMN],
        errors="coerce",
        format="%Y-%m-%d",
    )
    if parsed_analysis_dates.isna().any():
        raise ValueError(
            "The browser results contain an invalid or blank "
            f"'{ANALYSIS_RUN_DATE_COLUMN}'."
        )

    unique_analysis_dates = parsed_analysis_dates.drop_duplicates()
    if len(unique_analysis_dates) != 1:
        raise ValueError(
            "The browser results must contain exactly one "
            f"'{ANALYSIS_RUN_DATE_COLUMN}'."
        )

    analysis_run_datetime = unique_analysis_dates.iloc[0].to_pydatetime()

    parsed_cutoff_dates = pd.to_datetime(
        results[CUTOFF_DATE_COLUMN],
        errors="coerce",
        format="%Y-%m-%d",
    )
    if parsed_cutoff_dates.isna().any():
        raise ValueError(
            "The browser results contain an invalid or blank "
            f"'{CUTOFF_DATE_COLUMN}'."
        )

    unique_cutoff_dates = parsed_cutoff_dates.drop_duplicates()
    if len(unique_cutoff_dates) != 1:
        raise ValueError(
            "The browser results must contain exactly one "
            f"'{CUTOFF_DATE_COLUMN}'."
        )

    cutoff_date = unique_cutoff_dates.iloc[0]

    config = load_config()
    tracker_path, _ = discover_latest_tracker(config, skip_invalid_dates=True)
    total_count, before_cutoff_count, _ = calculate_tracker_counts(
        tracker_path,
        cutoff_date,
        config["tracker"]["sheet_name"],
    )

    subject = (
        "ACES XML Report - Before "
        f"{cutoff_date:%Y-%m-%d} | "
        f"{analysis_run_datetime:%Y-%m-%d}"
    )
    body_html = build_email_html(
        tracker_path=tracker_path,
        run_datetime=analysis_run_datetime,
        cutoff_date=cutoff_date,
        total_count=total_count,
        before_cutoff_count=before_cutoff_count,
        results=results,
    )

    send_outlook_email(subject, body_html)

    print("Report email sent.")
    print(f"Email subject: {subject}")
