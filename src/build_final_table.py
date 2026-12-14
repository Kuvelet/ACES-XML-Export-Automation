import argparse
from datetime import date
from pathlib import Path

import pandas as pd

from cutoff_date import (
    CUTOFF_DATE_COLUMN,
    add_cutoff_date_argument,
    resolve_cutoff_date,
)
from discover_latest_tracker import load_config
from filter_tracker import (
    ANALYSIS_RUN_DATE_COLUMN,
    clean_text,
    filter_tracker,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIRECTORY = PROJECT_ROOT / "output"
DIAGNOSTICS_DIRECTORY = PROJECT_ROOT / "diagnostics"


def normalize_join_key(series: pd.Series) -> pd.Series:
    """
    Create a normalized matching key.

    Ignore capitalization and repeated whitespace when matching.
    The original display values are preserved in separate columns.
    """
    normalized = clean_text(series)
    normalized = normalized.str.casefold()

    return normalized


def read_part_type_mapping(
    config: dict,
) -> tuple[pd.DataFrame, int, int, int]:
    """
    Read and prepare the ACES-to-PIM mapping.

    Returns:
        - Cleaned mapping table.
        - Original source row count.
        - Number of unique mapping rows.
        - Number of ACES terms with multiple PIM descriptions.
    """
    columns = config["columns"]

    aces_column = columns["aces_part_terminology"]
    pim_column = columns["pim_description"]

    mapping_path = Path(config["paths"]["part_type_mapping"])
    sheet_name = config["part_type_mapping"]["sheet_name"]

    mapping = pd.read_excel(
        mapping_path,
        sheet_name=sheet_name,
        usecols=[
            aces_column,
            pim_column,
        ],
        dtype="string",
        engine="openpyxl",
    )

    source_row_count = len(mapping)

    mapping[aces_column] = clean_text(mapping[aces_column])
    mapping[pim_column] = clean_text(mapping[pim_column])

    mapping = mapping.dropna(
        subset=[aces_column]
    ).copy()

    mapping["_aces_join_key"] = normalize_join_key(
        mapping[aces_column]
    )

    mapping = mapping.drop_duplicates(
        subset=[
            "_aces_join_key",
            pim_column,
        ]
    ).reset_index(drop=True)

    unique_mapping_row_count = len(mapping)

    descriptions_per_aces = (
        mapping.dropna(subset=[pim_column])
        .groupby("_aces_join_key", dropna=False)[pim_column]
        .nunique(dropna=True)
    )

    multiple_mapping_count = int(
        descriptions_per_aces.gt(1).sum()
    )

    return (
        mapping[
            [
                "_aces_join_key",
                pim_column,
            ]
        ].copy(),
        source_row_count,
        unique_mapping_row_count,
        multiple_mapping_count,
    )


def read_brand_mapping(
    config: dict,
) -> tuple[pd.DataFrame, int, int, int]:
    """
    Read and prepare the brand mapping.

    Blank SRP5 values are preserved because they are valid.
    """
    columns = config["columns"]

    brand_column = columns["brand_label"]
    aaia_column = columns["aaia_brand_id"]
    srp5_column = columns["srp5"]
    interchange_column = columns["interchange"]

    mapping_path = Path(config["paths"]["brand_mapping"])
    sheet_name = config["brand_mapping"]["sheet_name"]

    mapping = pd.read_excel(
        mapping_path,
        sheet_name=sheet_name,
        usecols=[
            brand_column,
            aaia_column,
            srp5_column,
            interchange_column,
        ],
        dtype="string",
        engine="openpyxl",
    )

    source_row_count = len(mapping)

    for column in [
        brand_column,
        aaia_column,
        srp5_column,
        interchange_column,
    ]:
        mapping[column] = clean_text(mapping[column])

    mapping = mapping.dropna(
        subset=[brand_column]
    ).copy()

    mapping["_brand_join_key"] = normalize_join_key(
        mapping[brand_column]
    )

    mapping = mapping.drop_duplicates(
        subset=[
            "_brand_join_key",
            aaia_column,
            srp5_column,
            interchange_column,
        ]
    ).reset_index(drop=True)

    unique_mapping_row_count = len(mapping)

    brand_mapping_counts = (
        mapping.groupby("_brand_join_key", dropna=False)
        .size()
    )

    multiple_mapping_count = int(
        brand_mapping_counts.gt(1).sum()
    )

    return (
        mapping[
            [
                "_brand_join_key",
                aaia_column,
                srp5_column,
                interchange_column,
            ]
        ].copy(),
        source_row_count,
        unique_mapping_row_count,
        multiple_mapping_count,
    )


def build_final_table(cutoff_date: date) -> tuple[pd.DataFrame, Path]:
    """
    Build the final input table for the browser automation.

    Returns:
        - The completed final table.
        - The exact CSV path created during this run.

    Processing order:
        1. Find the latest tracker.
        2. Keep tracker dates earlier than the selected cutoff date.
        3. Keep unique ACES/brand pairs, using the latest qualifying
           MDM load date for repeated pairs.
        4. Record the analysis run date and selected cutoff date.
        5. Join all matching PIM descriptions.
        6. Join brand information.
        7. Remove only exact duplicate final rows.
        8. Keep rows with a blank PIM Description so the browser results
           and email can mark them Failed while continuing the batch.
        9. Allow blank SRP5 values.
    """
    config = load_config()
    columns = config["columns"]
    rules = config["rules"]

    last_load_column = columns["last_successful_load"]
    aces_column = columns["aces_part_terminology"]
    brand_column = columns["brand_label"]
    pim_column = columns["pim_description"]
    aaia_column = columns["aaia_brand_id"]
    srp5_column = columns["srp5"]
    interchange_column = columns["interchange"]

    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    DIAGNOSTICS_DIRECTORY.mkdir(parents=True, exist_ok=True)

    tracker_pairs, report_date = filter_tracker(cutoff_date)

    report_date_text = report_date.strftime("%Y%m%d")
    cutoff_date_text = cutoff_date.strftime("%Y%m%d")

    tracker_pairs["_aces_join_key"] = normalize_join_key(
        tracker_pairs[aces_column]
    )

    tracker_pairs["_brand_join_key"] = normalize_join_key(
        tracker_pairs[brand_column]
    )

    original_pair_count = len(tracker_pairs)

    print()
    print("Reading part-type mapping...")

    (
        part_mapping,
        part_source_rows,
        part_unique_rows,
        multiple_pim_term_count,
    ) = read_part_type_mapping(config)

    print(f"  Source mapping rows: {part_source_rows:,}")
    print(f"  Unique mapping rows: {part_unique_rows:,}")
    print(
        "  ACES terms with multiple PIM descriptions: "
        f"{multiple_pim_term_count:,}"
    )

    print()
    print("Reading brand mapping...")

    (
        brand_mapping,
        brand_source_rows,
        brand_unique_rows,
        multiple_brand_mapping_count,
    ) = read_brand_mapping(config)

    print(f"  Source mapping rows: {brand_source_rows:,}")
    print(f"  Unique mapping rows: {brand_unique_rows:,}")
    print(
        "  Brand labels with multiple mappings: "
        f"{multiple_brand_mapping_count:,}"
    )

    print()
    print("Performing part-type left join...")

    after_part_join = tracker_pairs.merge(
        part_mapping,
        how="left",
        on="_aces_join_key",
        validate="many_to_many",
        indicator="_part_join_result",
    )

    unmatched_part_types = (
        after_part_join.loc[
            after_part_join["_part_join_result"].eq("left_only"),
            [
                aces_column,
                brand_column,
            ],
        ]
        .drop_duplicates()
        .sort_values(
            by=[
                aces_column,
                brand_column,
            ],
            kind="stable",
        )
        .reset_index(drop=True)
    )

    unmatched_part_count = len(unmatched_part_types)

    print(f"  Rows after part-type join: {len(after_part_join):,}")
    print(f"  Unmatched ACES terminologies: {unmatched_part_count:,}")

    after_part_join = after_part_join.drop(
        columns=["_part_join_result"]
    )

    print()
    print("Performing brand left join...")

    after_brand_join = after_part_join.merge(
        brand_mapping,
        how="left",
        on="_brand_join_key",
        validate="many_to_many",
        indicator="_brand_join_result",
    )

    unmatched_brands = (
        after_brand_join.loc[
            after_brand_join["_brand_join_result"].eq("left_only"),
            [
                brand_column,
            ],
        ]
        .drop_duplicates()
        .sort_values(
            by=[brand_column],
            kind="stable",
        )
        .reset_index(drop=True)
    )

    unmatched_brand_count = len(unmatched_brands)

    print(f"  Rows after brand join: {len(after_brand_join):,}")
    print(f"  Unmatched Brand Labels: {unmatched_brand_count:,}")

    after_brand_join = after_brand_join.drop(
        columns=["_brand_join_result"]
    )

    final_columns = [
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

    final_table = after_brand_join[
        final_columns
    ].copy()

    rows_before_final_deduplication = len(final_table)

    final_table = final_table.drop_duplicates(
        subset=final_columns
    ).reset_index(drop=True)

    exact_duplicates_removed = (
        rows_before_final_deduplication - len(final_table)
    )

    final_table = final_table.sort_values(
        by=[
            aces_column,
            brand_column,
            pim_column,
            last_load_column,
            aaia_column,
            srp5_column,
            interchange_column,
        ],
        kind="stable",
        na_position="last",
    ).reset_index(drop=True)

    missing_pim_rows = final_table.loc[
        final_table[pim_column].isna(),
        final_columns,
    ].copy()

    missing_pim_count = len(missing_pim_rows)
    blank_srp5_count = int(final_table[srp5_column].isna().sum())

    unmatched_part_path = (
        DIAGNOSTICS_DIRECTORY
        / (
            f"unmatched_part_types_{report_date_text}_cutoff_"
            f"{cutoff_date_text}.csv"
        )
    )

    unmatched_brand_path = (
        DIAGNOSTICS_DIRECTORY
        / (
            f"unmatched_brands_{report_date_text}_cutoff_"
            f"{cutoff_date_text}.csv"
        )
    )

    missing_pim_path = (
        DIAGNOSTICS_DIRECTORY
        / (
            f"missing_pim_description_{report_date_text}_cutoff_"
            f"{cutoff_date_text}.csv"
        )
    )

    unmatched_part_types.to_csv(
        unmatched_part_path,
        index=False,
        encoding="utf-8-sig",
    )

    unmatched_brands.to_csv(
        unmatched_brand_path,
        index=False,
        encoding="utf-8-sig",
    )

    missing_pim_rows.to_csv(
        missing_pim_path,
        index=False,
        encoding="utf-8-sig",
        date_format="%Y-%m-%d",
    )

    print()
    print("Final summary:")
    print(f"  Original unique pairs: {original_pair_count:,}")
    print(
        "  Rows before final deduplication: "
        f"{rows_before_final_deduplication:,}"
    )
    print(
        "  Exact final duplicates removed: "
        f"{exact_duplicates_removed:,}"
    )
    print(f"  Final unique rows: {len(final_table):,}")
    print(f"  Missing PIM Description rows: {missing_pim_count:,}")
    print(
        "  Blank SRP5 rows: "
        f"{blank_srp5_count:,} (allowed)"
    )

    print()
    print("First 10 final rows:")

    if final_table.empty:
        print("  The final table is empty.")
    else:
        print(final_table.head(10).to_string(index=False))

    print()
    print(f"Unmatched part types: {unmatched_part_path}")
    print(f"Unmatched brands: {unmatched_brand_path}")
    print(f"Missing PIM descriptions: {missing_pim_path}")

    if missing_pim_count > 0:
        print(
            "WARNING: Rows with a blank PIM Description will remain in "
            "the final CSV. Browser automation will mark those rows "
            "Failed without opening Chromium, then continue."
        )

    allow_blank_srp5 = rules.get(
        "allow_blank_srp5",
        True,
    )

    if not allow_blank_srp5 and blank_srp5_count > 0:
        raise ValueError(
            f"{blank_srp5_count} final row(s) have a blank "
            f"'{srp5_column}'. The final CSV was not created."
        )

    final_output_path = (
        OUTPUT_DIRECTORY
        / (
            f"ACES_BeforeCutoff_Final_{report_date_text}_Cutoff_"
            f"{cutoff_date_text}.csv"
        )
    )

    final_table.to_csv(
        final_output_path,
        index=False,
        encoding="utf-8-sig",
        date_format="%Y-%m-%d",
    )

    print()
    print(f"Final CSV: {final_output_path}")
    print("FINAL TABLE CREATED SUCCESSFULLY")

    return final_table, final_output_path


def parse_arguments() -> argparse.Namespace:
    """Read the optional cutoff date from the command line."""
    parser = argparse.ArgumentParser(
        description="Build the final PIM table using a selected cutoff date."
    )
    add_cutoff_date_argument(parser)
    return parser.parse_args()


def main() -> None:
    arguments = parse_arguments()
    cutoff_date = resolve_cutoff_date(arguments.cutoff_date)
    build_final_table(cutoff_date)


if __name__ == "__main__":
    main()
