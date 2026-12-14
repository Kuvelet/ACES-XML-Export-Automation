import json
import re
from datetime import date, datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "config.json"


def load_config() -> dict:
    """Load the project settings from config.json."""
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(
            "Private config/config.json is required. "
            "See config/config.example.json for its structure."
        )
    config_text = CONFIG_PATH.read_text(encoding="utf-8")
    return json.loads(config_text)


def discover_latest_tracker(
    config: dict, *, skip_invalid_dates: bool = False
) -> tuple[Path, date]:
    """Find the newest tracker. Only the reporting lookup skips impossible dates."""
    tracker_directory = Path(config["paths"]["tracker_directory"])
    filename_pattern = re.compile(
        config["tracker"]["file_name_regex"],
        flags=re.IGNORECASE,
    )
    date_format = config["tracker"]["date_format"]

    if not tracker_directory.exists():
        raise FileNotFoundError(
            f"Tracker directory is not accessible: {tracker_directory}"
        )

    candidates: list[tuple[date, Path]] = []

    for file_path in tracker_directory.iterdir():
        if not file_path.is_file():
            continue

        match = filename_pattern.fullmatch(file_path.name)

        if match is None:
            continue

        filename_date_text = match.group(1)

        try:
            report_date = datetime.strptime(
                filename_date_text,
                date_format,
            ).date()
        except ValueError as error:
            if skip_invalid_dates:
                continue
            raise ValueError(
                f"Invalid date in tracker filename: {file_path.name}"
            ) from error

        candidates.append((report_date, file_path))

    if not candidates:
        raise FileNotFoundError(
            "No tracker files matched the configured filename pattern."
        )

    print("Available tracker files:")

    for report_date, file_path in sorted(candidates):
        print(f"  {report_date.isoformat()} | {file_path.name}")

    selected_date, selected_path = max(
        candidates,
        key=lambda candidate: candidate[0],
    )

    print()
    print("Selected tracker:")
    print(f"  Report date: {selected_date.isoformat()}")
    print(f"  File: {selected_path}")

    return selected_path, selected_date


def main() -> None:
    config = load_config()
    discover_latest_tracker(config)


if __name__ == "__main__":
    main()
