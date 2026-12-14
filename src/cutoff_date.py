import argparse
from datetime import date


CUTOFF_DATE_COLUMN = "Selected Cutoff Date"
CUTOFF_DATE_FORMAT = "%Y-%m-%d"


def parse_cutoff_date(value: str) -> date:
    """Parse a cutoff date in strict YYYY-MM-DD format."""
    cleaned_value = value.strip()

    try:
        return date.fromisoformat(cleaned_value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Cutoff date must be a valid date in YYYY-MM-DD format, "
            "for example 2026-02-01."
        ) from error


def add_cutoff_date_argument(
    parser: argparse.ArgumentParser,
) -> None:
    """Add the shared optional cutoff-date command-line argument."""
    parser.add_argument(
        "--cutoff-date",
        type=parse_cutoff_date,
        help=(
            "Keep tracker rows whose MDM Last Successful File Load is "
            "earlier than this date. Format: YYYY-MM-DD. If omitted, "
            "the script prompts for the date."
        ),
    )


def resolve_cutoff_date(value: date | None) -> date:
    """Use the command-line value or prompt until a valid date is entered."""
    if value is not None:
        return value

    while True:
        entered_value = input(
            "Enter cutoff date (YYYY-MM-DD): "
        )

        try:
            return parse_cutoff_date(entered_value)
        except argparse.ArgumentTypeError as error:
            print(f"Invalid cutoff date: {error}")
