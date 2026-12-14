import argparse
import platform
import sys
import time
import traceback
from datetime import date, datetime
from pathlib import Path
from typing import TextIO

from build_final_table import build_final_table
from cutoff_date import (
    add_cutoff_date_argument,
    resolve_cutoff_date,
)
from inspect_workbooks import main as inspect_workbooks
from validate_final_table import validate_final_table


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOGS_DIRECTORY = PROJECT_ROOT / "logs"


class TeeStream:
    """
    Send printed output to multiple locations at the same time.

    This lets us display output in PowerShell while also saving the
    same output in a log file.
    """

    def __init__(self, *streams: TextIO) -> None:
        self.streams = streams

    def write(self, text: str) -> int:
        for stream in self.streams:
            stream.write(text)
            stream.flush()

        return len(text)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()

    def isatty(self) -> bool:
        return any(
            getattr(stream, "isatty", lambda: False)()
            for stream in self.streams
        )


def parse_arguments() -> argparse.Namespace:
    """Read the optional cutoff date from the command line."""
    parser = argparse.ArgumentParser(
        description=(
            "Run the complete ACES XML automation using a selected "
            "cutoff date."
        )
    )
    add_cutoff_date_argument(parser)
    return parser.parse_args()


def main(cutoff_date: date | None = None) -> int:
    """
    Run the complete cutoff-date automation pipeline.

    Processing order:
        1. Inspect the three source workbooks.
        2. Build the final CSV using the selected cutoff date.
        3. Validate the final CSV.
        4. Process every CSV row through the PIM website.
        5. Send the Outlook report from the browser automation.

    Returns:
        0 only when the complete pipeline succeeds.
        1 when any pipeline step fails.
    """
    if cutoff_date is None:
        arguments = parse_arguments()
        cutoff_date = resolve_cutoff_date(arguments.cutoff_date)

    LOGS_DIRECTORY.mkdir(parents=True, exist_ok=True)

    start_timer = time.perf_counter()
    started_at = datetime.now()
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")

    log_path = LOGS_DIRECTORY / (
        f"pipeline_run_{timestamp}_cutoff_"
        f"{cutoff_date:%Y%m%d}.log"
    )

    original_stdout = sys.stdout
    original_stderr = sys.stderr

    exit_code = 1

    with log_path.open(
        mode="w",
        encoding="utf-8",
        newline="",
    ) as log_file:
        sys.stdout = TeeStream(original_stdout, log_file)
        sys.stderr = TeeStream(original_stderr, log_file)

        try:
            print("=" * 70)
            print("ACES XML EXPORT AUTOMATION")
            print("=" * 70)
            print(f"Pipeline started: {started_at:%Y-%m-%d %H:%M:%S}")
            print(f"Project folder: {PROJECT_ROOT}")
            print(f"Python version: {platform.python_version()}")
            print(f"Selected cutoff date: {cutoff_date:%Y-%m-%d}")
            print(f"Log file: {log_path}")
            print()

            print("=" * 70)
            print("STEP 1: INSPECT SOURCE WORKBOOKS")
            print("=" * 70)

            inspect_workbooks()

            print()
            print("=" * 70)
            print("STEP 2: BUILD FINAL TABLE")
            print("=" * 70)

            final_table, final_csv_path = build_final_table(cutoff_date)

            print()
            print("=" * 70)
            print("STEP 3: VALIDATE FINAL TABLE")
            print("=" * 70)

            validate_final_table(final_csv_path)

            print()
            print("=" * 70)
            print("STEP 4: RUN FULL PIM BROWSER AUTOMATION")
            print("=" * 70)
            print(f"Validated browser input: {final_csv_path}")
            print("Rows requested: all rows")
            print(
                "The Outlook report will be sent after the browser "
                "batch finishes."
            )

            from browser_automation import run_browser_automation

            browser_exit_code = run_browser_automation(
                csv_path=final_csv_path,
                max_rows=0,
            )

            if browser_exit_code != 0:
                raise RuntimeError(
                    "The browser automation or Outlook email step "
                    "reported a failure. Review the browser results CSV "
                    "and this pipeline log for details."
                )

            finished_at = datetime.now()
            elapsed_seconds = time.perf_counter() - start_timer

            print()
            print("=" * 70)
            print("PIPELINE COMPLETED SUCCESSFULLY")
            print("=" * 70)
            print(f"Final table rows: {len(final_table):,}")
            print(f"Final CSV: {final_csv_path}")
            print("PIM browser automation: Successful")
            print("Outlook report email: Sent")
            print(f"Pipeline finished: {finished_at:%Y-%m-%d %H:%M:%S}")
            print(f"Total run time: {elapsed_seconds:.2f} seconds")
            print(f"Log saved to: {log_path}")

            exit_code = 0

        except Exception as error:
            finished_at = datetime.now()
            elapsed_seconds = time.perf_counter() - start_timer

            print()
            print("=" * 70)
            print("PIPELINE FAILED")
            print("=" * 70)
            print(f"Error type: {type(error).__name__}")
            print(f"Error message: {error}")
            print(f"Pipeline stopped: {finished_at:%Y-%m-%d %H:%M:%S}")
            print(f"Total run time: {elapsed_seconds:.2f} seconds")
            print()
            print("Complete error traceback:")
            traceback.print_exc()
            print()
            print(f"Failure log saved to: {log_path}")

            exit_code = 1

        finally:
            sys.stdout = original_stdout
            sys.stderr = original_stderr

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
