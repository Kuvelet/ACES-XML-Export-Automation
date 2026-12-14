from pathlib import Path

import pandas as pd

from cutoff_date import CUTOFF_DATE_COLUMN
from discover_latest_tracker import load_config


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIRECTORY = PROJECT_ROOT / "output"
ANALYSIS_RUN_DATE_COLUMN = "Analysis Run Date"


def find_latest_final_csv() -> Path:
    """
    Find the most recently written final CSV.

    This is a fallback for running validate_final_table.py by itself.
    The complete main pipeline passes the exact newly created CSV instead.
    """
    final_files = list(
        OUTPUT_DIRECTORY.glob(
            "ACES_BeforeCutoff_Final_*_Cutoff_*.csv"
        )
    )

    if not final_files:
        raise FileNotFoundError(
            "No final CSV was found in the output folder. "
            "Run build_final_table.py first."
        )

    return max(final_files, key=lambda path: path.stat().st_mtime_ns)


def validate_final_table(final_path: Path | None = None) -> None:
    """
    Validate the latest final CSV.

    Required behavior:
        - Exact duplicate final rows are not permitted.
        - Blank PIM Description values are retained for row-level failure
          reporting during browser automation.
        - Blank SRP5 values are permitted.
        - One ACES/brand pair can legitimately have multiple rows.
        - MDM load dates, the analysis run date, and the selected cutoff
          date must be valid.
        - Every MDM load date must be earlier than the selected cutoff.
    """
    config = load_config()
    columns = config["columns"]

    last_load_column = columns["last_successful_load"]
    aces_column = columns["aces_part_terminology"]
    brand_column = columns["brand_label"]
    pim_column = columns["pim_description"]
    aaia_column = columns["aaia_brand_id"]
    srp5_column = columns["srp5"]
    interchange_column = columns["interchange"]

    required_columns = [
        aces_column,
        pim_column,
        brand_column,
        last_load_column,
        ANALYSIS_RUN_DATE_COLUMN,
        CUTOFF_DATE_COLUMN,
        aaia_column,
        srp5_column,
        interchange_column,
    ]

    if final_path is None:
        final_path = find_latest_final_csv()
    else:
        final_path = Path(final_path).resolve()

    if not final_path.is_file():
        raise FileNotFoundError(
            f"The final CSV was not found: {final_path}"
        )

    print(f"Validating: {final_path}")

    final_table = pd.read_csv(
        final_path,
        dtype="string",
        keep_default_na=True,
    )

    missing_columns = [
        column
        for column in required_columns
        if column not in final_table.columns
    ]

    unexpected_columns = [
        column
        for column in final_table.columns
        if column not in required_columns
    ]

    if missing_columns:
        raise ValueError(
            f"The final CSV is missing required columns: "
            f"{missing_columns}"
        )

    if unexpected_columns:
        raise ValueError(
            f"The final CSV contains unexpected columns: "
            f"{unexpected_columns}"
        )

    final_table = final_table[required_columns]

    parsed_last_load_dates = pd.to_datetime(
        final_table[last_load_column],
        errors="coerce",
        format="%Y-%m-%d",
    )
    parsed_analysis_run_dates = pd.to_datetime(
        final_table[ANALYSIS_RUN_DATE_COLUMN],
        errors="coerce",
        format="%Y-%m-%d",
    )
    parsed_cutoff_dates = pd.to_datetime(
        final_table[CUTOFF_DATE_COLUMN],
        errors="coerce",
        format="%Y-%m-%d",
    )

    invalid_last_load_count = int(parsed_last_load_dates.isna().sum())
    invalid_analysis_date_count = int(
        parsed_analysis_run_dates.isna().sum()
    )
    invalid_cutoff_date_count = int(
        parsed_cutoff_dates.isna().sum()
    )

    exact_duplicate_count = int(
        final_table.duplicated(
            subset=required_columns,
            keep=False,
        ).sum()
    )

    missing_value_counts = (
        final_table[required_columns]
        .isna()
        .sum()
    )

    missing_pim_count = int(
        missing_value_counts[pim_column]
    )

    blank_srp5_count = int(
        missing_value_counts[srp5_column]
    )

    print()
    print("Validation summary:")
    print(f"  Final rows: {len(final_table):,}")
    print(f"  Exact duplicate rows: {exact_duplicate_count:,}")
    print(f"  Invalid MDM load dates: {invalid_last_load_count:,}")
    print(
        "  Invalid analysis run dates: "
        f"{invalid_analysis_date_count:,}"
    )
    print(
        "  Invalid selected cutoff dates: "
        f"{invalid_cutoff_date_count:,}"
    )

    print()
    print("Missing-value counts:")
    print(missing_value_counts.to_string())

    print()
    print(
        f"Blank {srp5_column} rows: "
        f"{blank_srp5_count:,} (allowed)"
    )

    if (
        invalid_last_load_count > 0
        or invalid_analysis_date_count > 0
        or invalid_cutoff_date_count > 0
    ):
        invalid_date_rows = final_table.loc[
            parsed_last_load_dates.isna()
            | parsed_analysis_run_dates.isna()
            | parsed_cutoff_dates.isna(),
            required_columns,
        ]

        print()
        print("Rows with invalid or blank date values:")
        print(invalid_date_rows.to_string(index=False))

        raise ValueError(
            "VALIDATION FAILED: MDM load dates, Analysis Run Date, and "
            "Selected Cutoff Date must contain valid dates in "
            "YYYY-MM-DD format."
        )

    unique_analysis_dates = parsed_analysis_run_dates.drop_duplicates()
    if len(unique_analysis_dates) != 1:
        raise ValueError(
            "VALIDATION FAILED: The final CSV must contain exactly one "
            "Analysis Run Date."
        )

    analysis_run_date = unique_analysis_dates.iloc[0]
    unique_cutoff_dates = parsed_cutoff_dates.drop_duplicates()
    if len(unique_cutoff_dates) != 1:
        raise ValueError(
            "VALIDATION FAILED: The final CSV must contain exactly one "
            "Selected Cutoff Date."
        )

    cutoff_date = unique_cutoff_dates.iloc[0]
    not_stale_mask = parsed_last_load_dates >= cutoff_date
    not_stale_count = int(not_stale_mask.sum())

    print()
    print(f"Analysis run date: {analysis_run_date:%Y-%m-%d}")
    print(f"Selected cutoff date: {cutoff_date:%Y-%m-%d}")
    print(
        f"Rows satisfying {last_load_column} < "
        f"{cutoff_date:%Y-%m-%d}: "
        f"{len(final_table) - not_stale_count:,}"
    )

    if not_stale_count > 0:
        not_stale_rows = final_table.loc[
            not_stale_mask,
            required_columns,
        ]

        print()
        print("Rows that do not satisfy the selected cutoff-date rule:")
        print(not_stale_rows.to_string(index=False))

        raise ValueError(
            "VALIDATION FAILED: Found "
            f"{not_stale_count} row(s) whose MDM load date is not "
            f"earlier than the selected cutoff date "
            f"{cutoff_date:%Y-%m-%d}."
        )

    pair_counts = (
        final_table.groupby(
            [
                aces_column,
                brand_column,
            ],
            dropna=False,
        )
        .size()
        .reset_index(name="Final Row Count")
    )

    expanded_pairs = (
        pair_counts.loc[
            pair_counts["Final Row Count"] > 1
        ]
        .sort_values(
            by=[
                "Final Row Count",
                aces_column,
                brand_column,
            ],
            ascending=[
                False,
                True,
                True,
            ],
            kind="stable",
        )
        .reset_index(drop=True)
    )

    print()
    print("Pairs expanded by one-to-many mappings:")

    if expanded_pairs.empty:
        print("  No tracker pairs were expanded.")
    else:
        print(expanded_pairs.to_string(index=False))

        expanded_details = final_table.merge(
            expanded_pairs[
                [
                    aces_column,
                    brand_column,
                ]
            ],
            how="inner",
            on=[
                aces_column,
                brand_column,
            ],
        )

        expanded_details = expanded_details.sort_values(
            by=[
                aces_column,
                brand_column,
                pim_column,
            ],
            kind="stable",
            na_position="last",
        )

        print()
        print("Expanded mapping details:")
        print(expanded_details.to_string(index=False))

    if exact_duplicate_count > 0:
        duplicate_rows = final_table.loc[
            final_table.duplicated(
                subset=required_columns,
                keep=False,
            )
        ].sort_values(
            by=required_columns,
            kind="stable",
            na_position="last",
        )

        print()
        print("Exact duplicate row details:")
        print(duplicate_rows.to_string(index=False))

        raise ValueError(
            f"VALIDATION FAILED: Found "
            f"{exact_duplicate_count} exact duplicate rows."
        )

    if missing_pim_count > 0:
        missing_pim_rows = final_table.loc[
            final_table[pim_column].isna(),
            required_columns,
        ]

        print()
        print("Rows with blank PIM Description:")
        print(missing_pim_rows.to_string(index=False))

        print(
            "WARNING: Blank PIM Description rows are allowed through "
            "validation. They will be marked Failed without a browser "
            "attempt, and the batch will continue."
        )

    print()
    print("VALIDATION PASSED")


def main() -> None:
    validate_final_table()


if __name__ == "__main__":
    main()
