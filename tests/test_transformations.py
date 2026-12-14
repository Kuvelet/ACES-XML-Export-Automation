"""Offline checks for the real tracker and mapping transformations."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

import build_final_table as build
import discover_latest_tracker as discovery
import filter_tracker as tracker
from validate_final_table import validate_final_table


LOAD = "MDM Last Successful File Load"
TERM = "ACES Part Terminology"
BRAND = "Brand Label"
PIM = "PIM Description"
CUTOFF = date(2030, 1, 1)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    template = Path(__file__).parents[1] / "config" / "config.example.json"
    config = json.loads(template.read_text(encoding="utf-8"))
    config["paths"] = {
        "tracker_directory": str(tmp_path),
        "part_type_mapping": str(tmp_path / "parts.xlsx"),
        "brand_mapping": str(tmp_path / "brands.xlsx"),
    }
    config_path = tmp_path / "settings.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(discovery, "CONFIG_PATH", config_path)
    monkeypatch.setattr(tracker, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tracker, "OUTPUT_DIRECTORY", tmp_path / "output")
    monkeypatch.setattr(build, "OUTPUT_DIRECTORY", tmp_path / "output")
    monkeypatch.setattr(build, "DIAGNOSTICS_DIRECTORY", tmp_path / "diagnostics")
    return config


def test_tracker_selection_uses_calendar_dates_and_exact_names(settings, tmp_path):
    for name in [
        "Tracker_01012030.xlsx",
        "Tracker_12312029.xlsx",
        "Tracker_1022030.xlsx",
        "~$Tracker_01022030.xlsx",
        "Tracker_test_01032030.xlsx",
    ]:
        (tmp_path / name).touch()

    assert discovery.discover_latest_tracker(settings) == (
        tmp_path / "Tracker_01012030.xlsx",
        date(2030, 1, 1),
    )
    (tmp_path / "Tracker_02302030.xlsx").touch()
    with pytest.raises(ValueError, match="Invalid date in tracker filename"):
        discovery.discover_latest_tracker(settings)


def test_report_lookup_ignores_impossible_tracker_dates(settings, tmp_path):
    valid = tmp_path / "Tracker_01012030.xlsx"
    valid.touch()
    (tmp_path / "Tracker_02302030.xlsx").touch()
    assert discovery.discover_latest_tracker(settings, skip_invalid_dates=True) == (
        valid,
        date(2030, 1, 1),
    )


def test_cutoff_grouping_and_mapping_expansion(settings, tmp_path, monkeypatch):
    # Isolate workbook I/O. Exercise the production filter, joins and CSV validator.
    (tmp_path / "Tracker_01022030.xlsx").touch()
    inputs = {
        "Tracker": pd.DataFrame(
            [
                ("Part A", "Brand A", "2029-11-01"),
                ("Part A", "Brand A", "2029-12-31"),
                ("Part A", "Brand A", "2030-01-02"),
                ("Part B", "Brand B", "2030-01-01"),
                ("Part C", "Brand C", "2029-12-01"),
                ("Part D", "   ", "2029-12-01"),
            ],
            columns=[TERM, BRAND, LOAD],
        ),
        "Part Types": pd.DataFrame(
            [
                ("PART   A", "First"),
                ("part a", "First"),
                ("part a", "Second"),
            ],
            columns=[TERM, PIM],
        ),
        "Brands": pd.DataFrame(
            [
                (" brand a ", "0001", None, "Primary"),
                ("BRAND A", "0001", None, "Primary"),
                ("brand a", "0002", "S", "Secondary"),
            ],
            columns=[BRAND, "AAIA Brand ID", "SRP5", "Interchange"],
        ),
    }

    def read_sheet(path, *, sheet_name, usecols, **kwargs):
        return inputs[sheet_name][usecols].copy()

    monkeypatch.setattr(pd, "read_excel", read_sheet)
    result, csv_path = build.build_final_table(CUTOFF)
    validate_final_table(csv_path)

    assert len(result) == 5
    expanded = result.loc[result[TERM] == "Part A"]
    assert set(expanded[LOAD]) == {pd.Timestamp("2029-12-31")}
    assert set(zip(expanded[PIM], expanded["AAIA Brand ID"])) == {
        ("First", "0001"), ("First", "0002"),
        ("Second", "0001"), ("Second", "0002"),
    }
    assert expanded["SRP5"].isna().sum() == 2
    unmatched = result.loc[result[TERM] == "Part C"]
    assert len(unmatched) == 1
    assert unmatched[[PIM, "AAIA Brand ID", "Interchange"]].isna().all().all()
    for diagnostic in ["unmatched_brands", "unmatched_part_types", "missing_pim_description"]:
        report = next((tmp_path / "diagnostics").glob(f"{diagnostic}_*.csv"))
        assert len(pd.read_csv(report)) == 1

    # A downstream edit must be caught even if the original build was valid.
    invalid = pd.concat([result, result.iloc[[0]]], ignore_index=True)
    invalid.to_csv(csv_path, index=False)
    with pytest.raises(ValueError, match="exact duplicate rows"):
        validate_final_table(csv_path)
    result.loc[0, LOAD] = pd.Timestamp(CUTOFF)
    result.to_csv(csv_path, index=False)
    with pytest.raises(ValueError, match="not earlier than"):
        validate_final_table(csv_path)


def test_invalid_load_date_stops_processing_and_records_row(settings, tmp_path, monkeypatch):
    (tmp_path / "Tracker_01022030.xlsx").touch()
    source = pd.DataFrame({TERM: ["Part A"], BRAND: ["Brand A"], LOAD: ["invalid"]})
    monkeypatch.setattr(pd, "read_excel", lambda *args, **kwargs: source.copy())
    with pytest.raises(ValueError, match="invalid or blank"):
        tracker.filter_tracker(CUTOFF)
    diagnostic = next((tmp_path / "diagnostics").glob("invalid_tracker_dates_*.csv"))
    assert pd.read_csv(diagnostic)[LOAD].tolist() == ["invalid"]
    assert not (tmp_path / "output").exists()
