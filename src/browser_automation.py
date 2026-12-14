import argparse
import os
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import pandas as pd
from cutoff_date import CUTOFF_DATE_COLUMN
from playwright.sync_api import (
    Locator,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIRECTORY = PROJECT_ROOT / "output"
DIAGNOSTICS_DIRECTORY = PROJECT_ROOT / "diagnostics"
FAILURE_SCREENSHOT_DIRECTORY = DIAGNOSTICS_DIRECTORY / "browser_failures"

SCRIPT_VERSION = "V13_SELECTED_CUTOFF_DATE"

DEFAULT_TIMEOUT_MILLISECONDS = 60_000
LOGIN_TIMEOUT_MILLISECONDS = 60_000
EXPORT_DIALOG_CLOSE_TIMEOUT_MILLISECONDS = 120_000
POST_EXPORT_WAIT_MILLISECONDS = 6_000
MAX_ROW_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = [5, 15]
INVALID_REPORT_NAME_CHARACTERS = re.compile(
    r'[<>:"/\\|?*\x00-\x1F]'
)

REQUIRED_COLUMNS = [
    "ACES Part Terminology",
    "PIM Description",
    "Brand Label",
    "MDM Last Successful File Load",
    "Analysis Run Date",
    CUTOFF_DATE_COLUMN,
    "AAIA Brand ID",
    "SRP5",
    "Interchange",
]

REQUIRED_WEBSITE_INPUT_COLUMNS = [
    "PIM Description",
    "Brand Label",
    "AAIA Brand ID",
    "Interchange",
]


class PreExportAutomationError(RuntimeError):
    """A failure that occurred before Export was clicked."""

    def __init__(self, stage: str, original_error: Exception) -> None:
        self.stage = stage
        self.original_error = original_error
        super().__init__(f"{stage}: {original_error}")


class ExportOutcomeUnknownError(RuntimeError):
    """Export was attempted, but its final outcome could not be verified."""


def clean_csv_value(value: object) -> str:
    """Convert a CSV cell into clean text."""
    if pd.isna(value):
        return ""
    return str(value).strip()


def require_value(row: pd.Series, column_name: str) -> str:
    """Retrieve a required CSV value or raise an error if it is blank."""
    value = clean_csv_value(row[column_name])
    if not value:
        raise ValueError(
            f"Required website input '{column_name}' is blank."
        )
    return value


def find_missing_required_inputs(row: pd.Series) -> list[str]:
    """Return required website fields that are blank for this row."""
    return [
        column_name
        for column_name in REQUIRED_WEBSITE_INPUT_COLUMNS
        if not clean_csv_value(row[column_name])
    ]


def build_row_notes(
    status: str,
    failure_stage: str,
    missing_required_inputs: list[str],
) -> str:
    """Create a short business-friendly note for a failed row."""
    if status == "Success":
        return ""

    if missing_required_inputs:
        return "Missing " + ", ".join(missing_required_inputs)

    if status == "Export Outcome Unknown":
        return "Export result not confirmed"

    if failure_stage == "Browser startup or unexpected error":
        return "Browser startup failed"

    if failure_stage:
        return f"{failure_stage} failed"

    return "Automation failed"


def sanitize_report_name(pim_description: str) -> str:
    """Remove characters that are invalid in a Windows filename."""
    report_name = INVALID_REPORT_NAME_CHARACTERS.sub(
        "",
        pim_description,
    )
    report_name = " ".join(report_name.split()).rstrip(" .")

    if not report_name:
        raise ValueError(
            "The report name is blank after removing invalid "
            "filename characters."
        )

    return report_name


def build_report_name(
    pim_description: str,
    brand_label: str,
) -> str:
    """Create a filename-safe report name containing the brand label."""
    return sanitize_report_name(
        f"{pim_description}_{brand_label}"
    )


def load_input_csv(csv_path: Path, max_rows: int) -> pd.DataFrame:
    """Open and validate the final CSV."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Input CSV was not found: {csv_path}")

    data = pd.read_csv(
        csv_path,
        dtype="string",
        keep_default_na=True,
    )

    missing_columns = [
        column for column in REQUIRED_COLUMNS if column not in data.columns
    ]
    if missing_columns:
        raise ValueError(
            "The input CSV is missing required columns: "
            f"{missing_columns}"
        )

    data = data[REQUIRED_COLUMNS].copy()
    if data.empty:
        raise ValueError("The input CSV contains no data rows.")

    parsed_cutoff_dates = pd.to_datetime(
        data[CUTOFF_DATE_COLUMN],
        errors="coerce",
        format="%Y-%m-%d",
    )
    if parsed_cutoff_dates.isna().any():
        raise ValueError(
            f"The input CSV contains an invalid or blank "
            f"'{CUTOFF_DATE_COLUMN}'."
        )
    if len(parsed_cutoff_dates.drop_duplicates()) != 1:
        raise ValueError(
            f"The input CSV must contain exactly one "
            f"'{CUTOFF_DATE_COLUMN}'."
        )

    if max_rows < 0:
        raise ValueError("--max-rows cannot be negative.")
    if max_rows > 0:
        data = data.head(max_rows).copy()

    return data.reset_index(drop=True)


def login(page: Page) -> None:
    """Sign in with the credentials supplied by the execution environment."""
    page.goto(os.environ["PIM_LOGIN_URL"], wait_until="domcontentloaded")

    username_field = page.get_by_role("textbox", name="User Name")
    username_field.wait_for(
        state="visible",
        timeout=LOGIN_TIMEOUT_MILLISECONDS,
    )
    username_field.click()
    username_field.fill(os.environ["PIM_USERNAME"])

    password_field = page.get_by_role("textbox", name="Password")
    password_field.wait_for(
        state="visible",
        timeout=LOGIN_TIMEOUT_MILLISECONDS,
    )
    password_field.click()
    password_field.fill(os.environ["PIM_PASSWORD"])

    login_button = page.get_by_role("button", name="Log In")
    login_button.wait_for(
        state="visible",
        timeout=LOGIN_TIMEOUT_MILLISECONDS,
    )
    login_button.click()

    application_menu = page.get_by_role(
        "menuitem",
        name="Application",
        exact=True,
    )
    application_menu.wait_for(
        state="visible",
        timeout=LOGIN_TIMEOUT_MILLISECONDS,
    )


def select_application(page: Page, pim_description: str) -> None:
    """Search for and select an application using PIM Description."""
    page.get_by_role(
        "menuitem",
        name="Application",
        exact=True,
    ).click()
    page.get_by_role("link", name="Application Filter").click()

    clear_filter = page.locator(
        "tr:nth-child(2) > td:nth-child(3) "
        "> .e-input-group > .e-icons.e-input-clearfilter"
    )
    if clear_filter.count() > 0 and clear_filter.first.is_visible():
        clear_filter.first.click()

    page.locator(
        "tr:nth-child(2) > td:nth-child(3) "
        "> .e-input-group > .e-icons.e-input-filter"
    ).click()

    find_value = page.get_by_role("textbox", name="Find Value")
    find_value.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    find_value.click()
    find_value.fill(pim_description)
    find_value.press("Enter")

    matching_application = page.get_by_role(
        "gridcell",
        name=pim_description,
        exact=True,
    )
    matching_application.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    matching_application.click()

    page.get_by_role(
        "button",
        name="Select",
        exact=True,
    ).click()


def open_aces_srp5(page: Page) -> None:
    """Open Standards and then ACES SRP5."""
    standards_menu = page.get_by_role("menuitem", name="Standards")
    standards_menu.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    standards_menu.click()

    aces_srp5_menu = page.get_by_role("menuitem", name="ACES SRP5")
    aces_srp5_menu.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    aces_srp5_menu.click()


def populate_catalog_and_brand(
    page: Page,
    report_name: str,
    aaia_brand_id: str,
) -> None:
    """Populate Catalog Name and AAIA Brand Code."""
    catalog_name_field = page.get_by_role(
        "textbox",
        name="Catalog Name",
    )
    catalog_name_field.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    catalog_name_field.click()
    catalog_name_field.fill(report_name)

    aaia_brand_field = page.get_by_role(
        "textbox",
        name="AAIA Brand Code",
    )
    aaia_brand_field.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    aaia_brand_field.click()
    aaia_brand_field.fill(aaia_brand_id)


def select_srp5(page: Page, srp5: str) -> None:
    """Select SRP5. This function is skipped when SRP5 is blank."""
    print(f"  Opening SRP5 dropdown: {srp5}")

    srp5_section = page.locator("div").filter(
        has_text=re.compile(r"^Interchange SRP5 Value\(s\)$")
    ).nth(1)
    srp5_section.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    srp5_section.scroll_into_view_if_needed()
    srp5_section.click(force=True)
    page.wait_for_timeout(500)

    srp5_input = page.get_by_role("combobox", name="multiselect")
    srp5_input.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    srp5_input.click(force=True)
    srp5_input.fill(srp5)

    srp5_option = page.get_by_role(
        "option",
        name=srp5,
        exact=True,
    )
    srp5_option.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    srp5_option.scroll_into_view_if_needed()
    srp5_option.click(force=True)

    print(f"  SRP5 selected: {srp5}")


def select_interchange(page: Page, interchange: str) -> None:
    """Open and select the Interchange value."""
    print(f"  Opening Interchange dropdown: {interchange}")

    interchange_section = page.locator("div").filter(
        has_text=re.compile(r"^Interchange$")
    )
    interchange_section.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    interchange_section.scroll_into_view_if_needed()
    interchange_section.click(force=True)
    page.wait_for_timeout(500)

    interchange_input = page.get_by_role("combobox", name="Search")
    interchange_input.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    interchange_input.click(force=True)
    interchange_input.fill(interchange)

    interchange_option = page.get_by_role(
        "option",
        name=interchange,
        exact=True,
    )
    interchange_option.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    interchange_option.scroll_into_view_if_needed()
    interchange_option.click(force=True)

    print(f"  Interchange selected: {interchange}")


def select_regions(page: Page) -> None:
    """Select United States, Canada, and Mexico."""
    print("  Opening Regions dropdown...")

    regions_dropdown_button = page.locator(
        "tr:nth-child(2) > td > "
        ".e-multiselect.e-input-group > "
        ".e-multi-select-wrapper > "
        ".e-input-group-icon"
    )
    regions_dropdown_button.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    regions_dropdown_button.scroll_into_view_if_needed()

    region_input = page.get_by_role("combobox", name="multiselect")

    # The dropdown can visually hover without dispatching the click.
    # Try several increasingly direct click methods and verify that the
    # dropdown input became visible after each attempt.
    print("  Regions click attempt 1: forced icon click")
    regions_dropdown_button.click(force=True)
    page.wait_for_timeout(750)

    if not region_input.is_visible():
        print("  Regions click attempt 2: forced wrapper click")
        regions_dropdown_button.locator("xpath=..").click(force=True)
        page.wait_for_timeout(750)

    if not region_input.is_visible():
        print("  Regions click attempt 3: physical mouse click")
        icon_box = regions_dropdown_button.bounding_box()
        if icon_box is not None:
            page.mouse.click(
                icon_box["x"] + (icon_box["width"] / 2),
                icon_box["y"] + (icon_box["height"] / 2),
            )
            page.wait_for_timeout(750)

    if not region_input.is_visible():
        print("  Regions click attempt 4: DOM click event")
        regions_dropdown_button.dispatch_event("click")
        page.wait_for_timeout(750)

    if not region_input.is_visible():
        raise RuntimeError(
            "The Regions dropdown did not open after four click methods."
        )

    region_input.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )

    print("  Selecting United States...")
    region_input.click()
    region_input.fill("United States")
    usa_option = page.get_by_role(
        "option",
        name="United States (USA)",
        exact=True,
    )
    usa_option.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    usa_option.click()

    print("  Selecting Canada...")
    region_input.click()
    region_input.fill("Canada")
    canada_option = page.get_by_role(
        "option",
        name="Canada (CAN)",
        exact=True,
    )
    canada_option.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    canada_option.click()

    print("  Selecting Mexico...")
    region_input.click()
    region_input.fill("Mexico")
    mexico_option = page.get_by_role(
        "option",
        name="Mexico (MEX)",
        exact=True,
    )
    mexico_option.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    mexico_option.click()
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)

    print(
        "  Regions selected: United States, Canada, Mexico; "
        "dropdown closed with Escape"
    )


def wait_for_export_dialog_to_close(export_button: Locator) -> str:
    """Treat the export dialog closing as successful submission."""
    export_button.wait_for(
        state="hidden",
        timeout=EXPORT_DIALOG_CLOSE_TIMEOUT_MILLISECONDS,
    )
    success_message = "Export dialog closed after Export was clicked"
    print(f"  Success detected: {success_message}")
    return success_message


def start_export(page: Page) -> str:
    """Configure export, click Export, and wait for success."""
    print("  Selecting the ACES delivery option...")
    page.locator(
        "tr:nth-child(2) > td > .e-checkbox-wrapper > "
        "label > .e-icons"
    ).first.click()

    print("  Selecting Show AppPart Errors...")
    page.locator(
        "tr:nth-child(2) > td:nth-child(2) > "
        ".e-checkbox-wrapper > label > .e-icons"
    ).click()

    print("  Selecting Use BaseVehicleId...")
    page.locator(
        "td:nth-child(2) > .e-checkbox-wrapper > "
        "label > .e-icons"
    ).first.click()

    export_button = page.get_by_role(
        "button",
        name="Export",
        exact=True,
    )
    export_button.wait_for(
        state="visible",
        timeout=DEFAULT_TIMEOUT_MILLISECONDS,
    )
    print("  Waiting 2 seconds before clicking Export...")
    page.wait_for_timeout(2_000)
    try:
        export_button.click()
    except Exception as error:
        raise ExportOutcomeUnknownError(
            "The Export click was attempted, but Playwright could not "
            "verify whether the website accepted it."
        ) from error

    print("  Waiting for the export dialog to close...")

    try:
        success_message = wait_for_export_dialog_to_close(export_button)
    except PlaywrightTimeoutError as error:
        raise ExportOutcomeUnknownError(
            "Export was clicked, but the export dialog did not close "
            f"within {EXPORT_DIALOG_CLOSE_TIMEOUT_MILLISECONDS // 1_000} "
            "seconds. The row was not retried to prevent a duplicate export."
        ) from error
    except Exception as error:
        raise ExportOutcomeUnknownError(
            "Export was clicked, but its outcome could not be verified. "
            "The row was not retried to prevent a duplicate export."
        ) from error

    print("  Waiting 6 seconds before closing Chromium...")
    try:
        page.wait_for_timeout(POST_EXPORT_WAIT_MILLISECONDS)
    except Exception:
        # The export dialog already closed, so the success signal was received.
        pass

    return success_message


def process_one_row(
    playwright: Playwright,
    row: pd.Series,
    screenshot_path: Path,
) -> str:
    """Process one CSV row in a new Chromium browser."""
    pim_description = require_value(row, "PIM Description")
    brand_label = require_value(row, "Brand Label")
    report_name = build_report_name(
        pim_description,
        brand_label,
    )
    aaia_brand_id = require_value(row, "AAIA Brand ID")
    srp5 = clean_csv_value(row["SRP5"])
    interchange = require_value(row, "Interchange")

    browser = playwright.chromium.launch(
        headless=False,
        slow_mo=250,
    )
    context = browser.new_context()
    page = context.new_page()

    page.set_default_timeout(DEFAULT_TIMEOUT_MILLISECONDS)
    current_stage = "Login"

    try:
        print(f"  Report/Catalog Name: {report_name}")
        login(page)

        current_stage = "Application selection"
        select_application(page, pim_description)

        current_stage = "ACES SRP5 navigation"
        open_aces_srp5(page)

        current_stage = "Catalog and brand entry"
        populate_catalog_and_brand(
            page,
            report_name,
            aaia_brand_id,
        )

        current_stage = "SRP5 selection"
        if srp5:
            select_srp5(page, srp5)
        else:
            print("  SRP5 is blank; skipping SRP5 selection.")

        current_stage = "Interchange selection"
        select_interchange(page, interchange)

        current_stage = "Region selection"
        select_regions(page)

        current_stage = "Export preparation and submission"
        return start_export(page)

    except Exception as error:
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            page.screenshot(path=screenshot_path, full_page=True)
            print(f"  Failure screenshot: {screenshot_path}")
        except Exception as screenshot_error:
            print(
                "  Could not create failure screenshot: "
                f"{screenshot_error}"
            )

        if isinstance(error, ExportOutcomeUnknownError):
            raise

        raise PreExportAutomationError(
            current_stage,
            error,
        ) from error

    finally:
        try:
            context.close()
        finally:
            browser.close()


def save_results(
    results: list[dict[str, object]],
    results_path: Path,
) -> None:
    """Save browser results after every processed row."""
    results_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(results).to_csv(
        results_path,
        index=False,
        encoding="utf-8-sig",
    )


def run_browser_automation(csv_path: Path, max_rows: int) -> int:
    """Process CSV rows through the website."""
    input_data = load_input_csv(csv_path, max_rows)
    # The public source contains no deployment defaults. Check these once
    # before opening a browser or making any export requests.
    required_settings = ["PIM_LOGIN_URL", "PIM_USERNAME", "PIM_PASSWORD"]
    if max_rows == 0:
        required_settings.extend(["REPORT_RECIPIENT", "XML_EXPORT_DIRECTORY"])
    missing = [key for key in required_settings if not os.environ.get(key, "").strip()]
    if missing:
        raise ValueError("Missing environment settings: " + ", ".join(missing))

    run_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cutoff_date = pd.to_datetime(
        input_data[CUTOFF_DATE_COLUMN].iloc[0],
        format="%Y-%m-%d",
    )
    cutoff_date_text = cutoff_date.strftime("%Y%m%d")
    results_path = OUTPUT_DIRECTORY / (
        f"browser_results_{run_timestamp}_cutoff_"
        f"{cutoff_date_text}.csv"
    )
    screenshot_directory = FAILURE_SCREENSHOT_DIRECTORY / run_timestamp

    results: list[dict[str, object]] = []
    failed_row_count = 0

    print()
    print("=" * 70)
    print("PIM BROWSER AUTOMATION")
    print("=" * 70)
    print(f"Script version: {SCRIPT_VERSION}")
    print(f"Browser input: {csv_path}")
    print(f"Selected cutoff date: {cutoff_date:%Y-%m-%d}")
    print(f"Rows to process: {len(input_data):,}")
    print(f"Results file: {results_path}")

    with sync_playwright() as playwright:
        for dataframe_index, row in input_data.iterrows():
            csv_row_number = dataframe_index + 2
            pim_description = clean_csv_value(row["PIM Description"])
            brand_label = clean_csv_value(row["Brand Label"])

            print()
            print("-" * 70)
            print(
                f"Processing row {dataframe_index + 1:,} "
                f"of {len(input_data):,}"
            )
            print(f"  CSV row number: {csv_row_number}")
            print(f"  PIM Description: {pim_description}")
            print(f"  Brand Label: {brand_label}")
            print(
                "  MDM Last Successful File Load: "
                f"{clean_csv_value(row['MDM Last Successful File Load'])}"
            )
            print(
                "  Analysis Run Date: "
                f"{clean_csv_value(row['Analysis Run Date'])}"
            )

            row_started = datetime.now()
            status = "Failed Before Export"
            confirmation_message = ""
            error_message = ""
            failure_stage = ""
            attempt_count = 0
            screenshot_path = Path()

            missing_required_inputs = find_missing_required_inputs(row)

            if missing_required_inputs:
                failure_stage = "Input validation"
                error_message = (
                    "Required website input(s) are blank: "
                    + ", ".join(missing_required_inputs)
                )
                failed_row_count += 1
                attempt_numbers = range(0)

                print("  Status: Failed Before Export")
                print(f"  Failure stage: {failure_stage}")
                print(f"  Error: {error_message}")
                print(
                    "  Chromium was not opened and this row was not "
                    "retried because the source or mapping value must "
                    "be corrected. Continuing with the next row."
                )
            else:
                attempt_numbers = range(1, MAX_ROW_ATTEMPTS + 1)

            for attempt_number in attempt_numbers:
                attempt_count = attempt_number
                screenshot_path = (
                    screenshot_directory
                    / f"row_{csv_row_number:04d}_attempt_"
                    f"{attempt_number}.png"
                )

                print(
                    f"  Attempt {attempt_number} of "
                    f"{MAX_ROW_ATTEMPTS}"
                )

                try:
                    confirmation_message = process_one_row(
                        playwright,
                        row,
                        screenshot_path,
                    )
                    status = "Success"
                    error_message = ""
                    failure_stage = ""
                    print(
                        "  Status: Success "
                        f"(attempt {attempt_number})"
                    )
                    break

                except ExportOutcomeUnknownError as error:
                    status = "Export Outcome Unknown"
                    error_message = str(error)
                    failure_stage = "Export submission"
                    failed_row_count += 1
                    print("  Status: Export Outcome Unknown")
                    print(f"  Error: {error_message}")
                    print(
                        "  This row will not be retried because Export "
                        "may already have been accepted."
                    )
                    traceback.print_exc()
                    break

                except PreExportAutomationError as error:
                    error_message = str(error)
                    failure_stage = error.stage

                    if attempt_number < MAX_ROW_ATTEMPTS:
                        retry_delay = RETRY_DELAYS_SECONDS[
                            attempt_number - 1
                        ]
                        print(
                            f"  Attempt {attempt_number} failed before "
                            f"Export during: {failure_stage}"
                        )
                        print(f"  Error: {error_message}")
                        print(
                            f"  Retrying this row in {retry_delay} "
                            "seconds with a fresh browser..."
                        )
                        traceback.print_exc()
                        time.sleep(retry_delay)
                        continue

                    status = "Failed Before Export"
                    failed_row_count += 1
                    print("  Status: Failed Before Export")
                    print(f"  Failure stage: {failure_stage}")
                    print(f"  Error: {error_message}")
                    traceback.print_exc()
                    break

                except Exception as error:
                    error_message = str(error)
                    failure_stage = "Browser startup or unexpected error"

                    if attempt_number < MAX_ROW_ATTEMPTS:
                        retry_delay = RETRY_DELAYS_SECONDS[
                            attempt_number - 1
                        ]
                        print(
                            f"  Attempt {attempt_number} failed during: "
                            f"{failure_stage}"
                        )
                        print(f"  Error: {error_message}")
                        print(
                            f"  Retrying this row in {retry_delay} "
                            "seconds with a fresh browser..."
                        )
                        traceback.print_exc()
                        time.sleep(retry_delay)
                        continue

                    status = "Failed Before Export"
                    failed_row_count += 1
                    print("  Status: Failed Before Export")
                    print(f"  Failure stage: {failure_stage}")
                    print(f"  Error: {error_message}")
                    traceback.print_exc()
                    break

            notes = build_row_notes(
                status,
                failure_stage,
                missing_required_inputs,
            )

            row_finished = datetime.now()
            results.append(
                {
                    "CSV Row Number": csv_row_number,
                    "ACES Part Terminology": clean_csv_value(
                        row["ACES Part Terminology"]
                    ),
                    "PIM Description": pim_description,
                    "Brand Label": brand_label,
                    "MDM Last Successful File Load": clean_csv_value(
                        row["MDM Last Successful File Load"]
                    ),
                    "Analysis Run Date": clean_csv_value(
                        row["Analysis Run Date"]
                    ),
                    CUTOFF_DATE_COLUMN: clean_csv_value(
                        row[CUTOFF_DATE_COLUMN]
                    ),
                    "AAIA Brand ID": clean_csv_value(
                        row["AAIA Brand ID"]
                    ),
                    "SRP5": clean_csv_value(row["SRP5"]),
                    "Interchange": clean_csv_value(row["Interchange"]),
                    "Status": status,
                    "Notes": notes,
                    "Attempt Count": attempt_count,
                    "Failure Stage": failure_stage,
                    "Confirmation Message": confirmation_message,
                    "Error Message": error_message,
                    "Failure Screenshot": (
                        ""
                        if status == "Success" or not screenshot_path.name
                        else str(screenshot_path)
                    ),
                    "Started At": row_started.strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    "Finished At": row_finished.strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                }
            )
            save_results(results, results_path)

    successful_row_count = len(results) - failed_row_count

    print()
    print("=" * 70)
    print("BROWSER AUTOMATION SUMMARY")
    print("=" * 70)
    print(f"Processed rows: {len(results):,}")
    print(f"Successful rows: {successful_row_count:,}")
    print(f"Failed rows: {failed_row_count:,}")
    print(f"Results CSV: {results_path}")

    email_failed = False
    if max_rows == 0:
        print()
        print("Preparing the full-run Outlook email report...")
        try:
            from send_report_email import send_automation_report

            send_automation_report(
                results_path=results_path,
                run_datetime=datetime.now(),
            )
        except Exception as error:
            email_failed = True
            print(f"Email report failed: {error}")
            traceback.print_exc()
    else:
        print()
        print(
            "Email report not sent because this was a limited test run. "
            "Use --max-rows 0 for the full batch and email."
        )

    return 1 if failed_row_count > 0 or email_failed else 0


def parse_arguments() -> argparse.Namespace:
    """Read command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Run PIM website automation using an explicitly "
            "selected final CSV."
        )
    )
    parser.add_argument(
        "--csv",
        required=True,
        help="Path to the validated final CSV.",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=1,
        help=(
            "Maximum rows to process. "
            "Use 1 for testing or 0 for every row."
        ),
    )
    return parser.parse_args()


def main() -> int:
    """Command-line entry point."""
    arguments = parse_arguments()
    csv_path = Path(arguments.csv).resolve()
    return run_browser_automation(csv_path, arguments.max_rows)


if __name__ == "__main__":
    sys.exit(main())
