"""Check orchestration and report rendering across the real module boundaries."""

from contextlib import nullcontext
from datetime import date
import json
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

import browser_automation as browser
import build_final_table as build
import discover_latest_tracker as discovery
import filter_tracker as tracker
import main as pipeline
import send_report_email as reports


@pytest.mark.parametrize("wrong_sheet", [False, True])
def test_full_pipeline_stops_on_structure_errors_and_reports_row_errors(
    tmp_path, monkeypatch, wrong_sheet
):
    # All workbooks and generated files stay in the test's temporary directory.
    template = Path(__file__).parents[1] / "config" / "config.example.json"
    config = json.loads(template.read_text(encoding="utf-8"))
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    config["paths"] = {
        "tracker_directory": str(inputs),
        "part_type_mapping": str(inputs / "parts.xlsx"),
        "brand_mapping": str(inputs / "brands.xlsx"),
    }
    config_path = tmp_path / "settings.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(discovery, "CONFIG_PATH", config_path)
    monkeypatch.setattr(pipeline, "LOGS_DIRECTORY", tmp_path / "logs")
    monkeypatch.setattr(tracker, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(build, "DIAGNOSTICS_DIRECTORY", tmp_path / "diagnostics")
    for module in [build, tracker, browser]:
        monkeypatch.setattr(module, "OUTPUT_DIRECTORY", tmp_path / "output")

    for key in ["PIM_LOGIN_URL", "PIM_USERNAME", "PIM_PASSWORD", "REPORT_RECIPIENT"]:
        monkeypatch.setenv(key, "unused-in-offline-tests")
    monkeypatch.setenv("XML_EXPORT_DIRECTORY", "Export & Review")
    monkeypatch.setattr(browser, "sync_playwright", Mock(return_value=nullcontext(None)))
    monkeypatch.setattr(browser, "process_one_row", Mock(return_value="Dialog closed"))
    monkeypatch.setattr(reports, "send_outlook_email", Mock())

    source = pd.DataFrame({
        "MDM Last Successful File Load": ["2029-12-30", "2029-12-31", "2030-01-01"],
        "ACES Part Terminology": ["Part A", "Part B", "Part C"],
        "Brand Label": ["Sample", "Sample", "Sample"],
    })
    source.to_excel(
        inputs / "Tracker_01022030.xlsx",
        sheet_name="Unexpected" if wrong_sheet else "Tracker",
        index=False,
    )
    pd.DataFrame({
        "ACES Part Terminology": ["Part A", "Part A"],
        "PIM Description": ["First <type>", "Second & third"],
    }).to_excel(inputs / "parts.xlsx", sheet_name="Part Types", index=False)
    pd.DataFrame({
        "Brand Label": ["Sample"],
        "AAIA Brand ID": ["0001"],
        "SRP5": [None],
        "Interchange": ["Primary"],
    }).to_excel(inputs / "brands.xlsx", sheet_name="Brands", index=False)

    # Both cases return failure, but only a bad sheet stops the whole batch.
    assert pipeline.main(date(2030, 1, 1)) == 1
    if wrong_sheet:
        browser.sync_playwright.assert_not_called()
        reports.send_outlook_email.assert_not_called()
        assert not (tmp_path / "output").exists()
        return

    assert browser.process_one_row.call_count == 2
    reports.send_outlook_email.assert_called_once()
    subject, body = reports.send_outlook_email.call_args.args
    assert "Before 2030-01-01" in subject
    assert "Tracker_01022030.xlsx" in body
    assert "First &lt;type&gt;" in body
    assert "Second &amp; third" in body
    assert "Export &amp; Review" in body
    assert body.count(">Successful<") == 2
    assert body.count(">Failed<") == 1
    assert "Missing PIM Description" in body
    assert "Part C" not in body
