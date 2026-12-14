from pathlib import Path

import pandas as pd

from discover_latest_tracker import (
    discover_latest_tracker,
    load_config,
)


def normalize_header(value: object) -> str:
    """
    Normalize an Excel header for reliable comparison.

    This allows capitalization and extra spaces to be ignored while
    searching for the required column headings.
    """
    if pd.isna(value):
        return ""

    return " ".join(str(value).split()).casefold()


def locate_table(
    workbook_path: Path,
    required_headers: list[str],
    preferred_sheet: str | None = None,
) -> tuple[str, int, list[str]]:
    """
    Find a worksheet and header row containing all required headers.

    Searches the first 30 rows of the configured worksheet.

    Returns:
        - Worksheet name.
        - One-based Excel header-row number.
        - Actual matching header values.
    """
    required_normalized = {
        normalize_header(header)
        for header in required_headers
    }

    with pd.ExcelFile(
        workbook_path,
        engine="openpyxl",
    ) as excel_file:
        print(f"  Worksheets: {excel_file.sheet_names}")

        sheets_to_search = excel_file.sheet_names

        if preferred_sheet is not None:
            matched_sheet = next(
                (
                    sheet
                    for sheet in excel_file.sheet_names
                    if sheet.casefold()
                    == preferred_sheet.casefold()
                ),
                None,
            )

            if matched_sheet is None:
                raise ValueError(
                    f"Worksheet '{preferred_sheet}' was not found in "
                    f"{workbook_path.name}. Available worksheets: "
                    f"{excel_file.sheet_names}"
                )

            sheets_to_search = [matched_sheet]

        for sheet_name in sheets_to_search:
            preview = pd.read_excel(
                excel_file,
                sheet_name=sheet_name,
                header=None,
                nrows=30,
                dtype=object,
            )

            for pandas_row_number, row in preview.iterrows():
                header_lookup: dict[str, str] = {}

                for value in row.tolist():
                    normalized = normalize_header(value)

                    if normalized:
                        header_lookup[normalized] = str(value).strip()

                if required_normalized.issubset(
                    header_lookup
                ):
                    actual_headers = [
                        header_lookup[
                            normalize_header(header)
                        ]
                        for header in required_headers
                    ]

                    excel_row_number = (
                        int(pandas_row_number) + 1
                    )

                    return (
                        sheet_name,
                        excel_row_number,
                        actual_headers,
                    )

    raise ValueError(
        f"Could not find required headers in "
        f"{workbook_path.name}: {required_headers}"
    )


def inspect_source(
    label: str,
    workbook_path: Path,
    required_headers: list[str],
    preferred_sheet: str | None = None,
) -> None:
    """
    Inspect one source workbook and display its table location.
    """
    print()
    print(f"{label}:")
    print(f"  File: {workbook_path}")

    if not workbook_path.is_file():
        raise FileNotFoundError(
            f"Workbook not found: {workbook_path}"
        )

    sheet_name, header_row, actual_headers = locate_table(
        workbook_path=workbook_path,
        required_headers=required_headers,
        preferred_sheet=preferred_sheet,
    )

    print(f"  Detected worksheet: {sheet_name}")
    print(f"  Detected header row: {header_row}")
    print(f"  Required headers found: {actual_headers}")

    if header_row != 1:
        print(
            "  WARNING: The headers were not found on row 1. "
            "The regular pipeline currently expects row 1."
        )


def main() -> None:
    """
    Inspect all three Excel workbooks used by the project.
    """
    config = load_config()
    columns = config["columns"]

    tracker_path, _report_date = discover_latest_tracker(
        config
    )

    inspect_source(
        label="TRACKER WORKBOOK",
        workbook_path=tracker_path,
        preferred_sheet=config["tracker"]["sheet_name"],
        required_headers=[
            columns["last_successful_load"],
            columns["aces_part_terminology"],
            columns["brand_label"],
        ],
    )

    inspect_source(
        label="PART-TYPE MAPPING WORKBOOK",
        workbook_path=Path(
            config["paths"]["part_type_mapping"]
        ),
        preferred_sheet=config[
            "part_type_mapping"
        ]["sheet_name"],
        required_headers=[
            columns["aces_part_terminology"],
            columns["pim_description"],
        ],
    )

    inspect_source(
        label="BRAND MAPPING WORKBOOK",
        workbook_path=Path(
            config["paths"]["brand_mapping"]
        ),
        preferred_sheet=config[
            "brand_mapping"
        ]["sheet_name"],
        required_headers=[
            columns["brand_label"],
            columns["aaia_brand_id"],
            columns["srp5"],
            columns["interchange"],
        ],
    )

    print()
    print("WORKBOOK INSPECTION PASSED")


if __name__ == "__main__":
    main()