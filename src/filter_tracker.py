import argparse
from datetime import date
from pathlib import Path

import pandas as pd

from cutoff_date import (
    CUTOFF_DATE_COLUMN,
    add_cutoff_date_argument,
    resolve_cutoff_date,
)
from discover_latest_tracker import discover_latest_tracker, load_config


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIRECTORY = PROJECT_ROOT / "output"
ANALYSIS_RUN_DATE_COLUMN = "Analysis Run Date"


def clean_text(series: pd.Series) -> pd.Series:
    """
    Clean text columns without changing the text's capitalization.

    - Converts values to pandas string type.
    - Removes leading and trailing spaces.
    - Replaces repeated whitespace with one space.
    - Converts empty strings to missing values.
    """
    cleaned = series.astype("string")
    cleaned = cleaned.str.strip()
    cleaned = cleaned.str.replace(r"\s+", " ", regex=True)
    cleaned = cleaned.mask(cleaned.eq(""))

    return cleaned


def filter_tracker(cutoff_date: date) -> tuple[pd.DataFrame, date]:
    """
    Find the latest tracker, keep rows before the selected cutoff date,
    and return unique ACES terminology and brand combinations.

    When a combination occurs more than once, keep its latest qualifying
    MDM load date. Also record the date on which this analysis was run.

    Returns:
        A tuple containing:
        - The filtered, unique ACES/brand pairs with their MDM load date
          and analysis run date.
        - The report date extracted from the tracker filename.
    """
    config = load_config()

    tracker_path, report_date = discover_latest_tracker(config)

    columns = config["columns"]

    last_load_column = columns["last_successful_load"]
    aces_column = columns["aces_part_terminology"]
    brand_column = columns["brand_label"]

    required_columns = [
        last_load_column,
        aces_column,
        brand_column,
    ]

    sheet_name = config["tracker"]["sheet_name"]

    print()
    print("Reading tracker columns...")

    tracker_data = pd.read_excel(
        tracker_path,
        sheet_name=sheet_name,
        usecols=required_columns,
        engine="openpyxl",
    )

    print(f"Source rows: {len(tracker_data):,}")

    parsed_dates = pd.to_datetime(
        tracker_data[last_load_column],
        errors="coerce",
        format="mixed",
    )

    invalid_date_mask = parsed_dates.isna()
    invalid_date_count = int(invalid_date_mask.sum())

    if invalid_date_count > 0:
        invalid_date_rows = tracker_data.loc[
            invalid_date_mask,
            required_columns,
        ].copy()

        diagnostics_directory = PROJECT_ROOT / "diagnostics"
        diagnostics_directory.mkdir(parents=True, exist_ok=True)

        invalid_date_path = (
            diagnostics_directory
            / f"invalid_tracker_dates_{report_date:%Y%m%d}.csv"
        )

        invalid_date_rows.to_csv(
            invalid_date_path,
            index=False,
            encoding="utf-8-sig",
        )

        print(f"Rows with invalid or blank dates: {invalid_date_count:,}")
        print(f"Invalid-date diagnostic: {invalid_date_path}")

        if config["rules"].get("strict_date_validation", True):
            raise ValueError(
                "The tracker contains invalid or blank values in "
                f"'{last_load_column}'. See: {invalid_date_path}"
            )

    tracker_data[last_load_column] = parsed_dates

    run_date = pd.Timestamp.now().normalize()
    selected_cutoff_date = pd.Timestamp(cutoff_date)

    print(f"Script run date: {run_date:%Y-%m-%d}")
    print(f"Selected cutoff date: {selected_cutoff_date:%Y-%m-%d}")
    print(
        f"Filter rule: {last_load_column} < "
        f"{selected_cutoff_date:%Y-%m-%d}"
    )

    stale_rows = tracker_data.loc[
        tracker_data[last_load_column] < selected_cutoff_date,
        [
            aces_column,
            brand_column,
            last_load_column,
        ],
    ].copy()

    stale_row_count = len(stale_rows)

    stale_rows[aces_column] = clean_text(stale_rows[aces_column])
    stale_rows[brand_column] = clean_text(stale_rows[brand_column])

    blank_aces_count = int(stale_rows[aces_column].isna().sum())
    blank_brand_count = int(stale_rows[brand_column].isna().sum())

    valid_pairs = stale_rows.dropna(
        subset=[
            aces_column,
            brand_column,
        ]
    ).copy()

    unique_pairs = (
        valid_pairs.groupby(
            [
                aces_column,
                brand_column,
            ],
            as_index=False,
            sort=False,
        )[last_load_column]
        .max()
    )

    unique_pairs[ANALYSIS_RUN_DATE_COLUMN] = run_date
    unique_pairs[CUTOFF_DATE_COLUMN] = selected_cutoff_date

    duplicate_pair_count = len(valid_pairs) - len(unique_pairs)

    unique_pairs = unique_pairs.sort_values(
        by=[
            aces_column,
            brand_column,
        ],
        kind="stable",
    ).reset_index(drop=True)

    print()
    print("Filter summary:")
    print(f"  Rows before selected cutoff date: {stale_row_count:,}")
    print(f"  Duplicate pair rows consolidated: {duplicate_pair_count:,}")
    print(f"  Unique ACES/brand pairs: {len(unique_pairs):,}")
    print(f"  Rows with blank ACES terminology: {blank_aces_count:,}")
    print(f"  Rows with blank Brand Label: {blank_brand_count:,}")

    print()
    print("First 10 unique pairs:")

    if unique_pairs.empty:
        print("  No rows matched the filter.")
    else:
        print(unique_pairs.head(10).to_string(index=False))

    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)

    preview_path = (
        OUTPUT_DIRECTORY
        / (
            f"filtered_pairs_{report_date:%Y%m%d}_cutoff_"
            f"{selected_cutoff_date:%Y%m%d}.csv"
        )
    )

    unique_pairs.to_csv(
        preview_path,
        index=False,
        encoding="utf-8-sig",
        date_format="%Y-%m-%d",
    )

    print()
    print(f"Preview CSV created: {preview_path}")

    return unique_pairs, report_date


def parse_arguments() -> argparse.Namespace:
    """Read the optional cutoff date from the command line."""
    parser = argparse.ArgumentParser(
        description="Filter the latest tracker using a selected cutoff date."
    )
    add_cutoff_date_argument(parser)
    return parser.parse_args()


def main() -> None:
    arguments = parse_arguments()
    cutoff_date = resolve_cutoff_date(arguments.cutoff_date)
    filter_tracker(cutoff_date)


if __name__ == "__main__":
    main()
