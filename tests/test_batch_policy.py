"""Exercise batch policy without launching Chromium or using an Outlook profile."""

from contextlib import nullcontext
from unittest.mock import Mock, call

import pandas as pd
import pytest

import browser_automation as browser
import send_report_email as reports


@pytest.fixture
def offline_batch(tmp_path, monkeypatch):
    for key in [
        "PIM_LOGIN_URL", "PIM_USERNAME", "PIM_PASSWORD",
        "REPORT_RECIPIENT", "XML_EXPORT_DIRECTORY",
    ]:
        monkeypatch.setenv(key, "unused-in-offline-tests")
    monkeypatch.setattr(browser, "OUTPUT_DIRECTORY", tmp_path)
    monkeypatch.setattr(browser, "sync_playwright", lambda: nullcontext(None))
    monkeypatch.setattr(browser, "process_one_row", Mock(return_value="Dialog closed"))
    monkeypatch.setattr(browser.time, "sleep", Mock())
    monkeypatch.setattr(reports, "send_automation_report", Mock())
    row = {
        "ACES Part Terminology": "Part A",
        "PIM Description": "Part A / Type 1",
        "Brand Label": "Brand A",
        "AAIA Brand ID": "0001",
        "Interchange": "Primary",
        "SRP5": "",
        "MDM Last Successful File Load": "2029-12-31",
        "Analysis Run Date": "2030-02-01",
        "Selected Cutoff Date": "2030-01-01",
    }
    csv_path = tmp_path / "input.csv"
    pd.DataFrame([row]).to_csv(csv_path, index=False)
    return csv_path, row


def test_missing_mapping_skips_browser_but_full_batch_reports_all_rows(offline_batch):
    csv_path, row = offline_batch
    pd.DataFrame([{**row, "PIM Description": ""}, row]).to_csv(csv_path, index=False)

    assert browser.run_browser_automation(csv_path, max_rows=0) == 1
    browser.process_one_row.assert_called_once()
    reports.send_automation_report.assert_called_once()
    result_path = reports.send_automation_report.call_args.kwargs["results_path"]
    result = pd.read_csv(result_path, keep_default_na=False)
    assert result["Attempt Count"].tolist() == [0, 1]
    assert result["Status"].tolist() == ["Failed Before Export", "Success"]
    assert result["Notes"].tolist() == ["Missing PIM Description", ""]


def test_only_failures_before_export_are_retried(offline_batch):
    csv_path, row = offline_batch
    pd.DataFrame([row, {**row, "PIM Description": "Part B"}]).to_csv(csv_path, index=False)
    timeout = browser.PreExportAutomationError("Application selection", TimeoutError())
    browser.process_one_row.side_effect = [
        timeout,
        timeout,
        "Dialog closed",
        browser.ExportOutcomeUnknownError("Confirmation timed out"),
    ]

    assert browser.run_browser_automation(csv_path, max_rows=2) == 1
    assert browser.time.sleep.call_args_list == [call(5), call(15)]
    assert browser.process_one_row.call_count == 4
    reports.send_automation_report.assert_not_called()
    result = pd.read_csv(next(csv_path.parent.glob("browser_results_*.csv")))
    assert result["Attempt Count"].tolist() == [3, 1]
    assert result["Status"].tolist() == ["Success", "Export Outcome Unknown"]
    assert result.loc[1, "Notes"] == "Export result not confirmed"


@pytest.mark.parametrize("failure", ["click", "confirmation"])
def test_uncertain_export_is_classified_at_submission(failure):
    page = Mock()
    button = page.get_by_role.return_value
    if failure == "click":
        button.click.side_effect = TimeoutError()
    else:
        button.wait_for.side_effect = [None, browser.PlaywrightTimeoutError("No response")]

    with pytest.raises(browser.ExportOutcomeUnknownError):
        browser.start_export(page)
    button.click.assert_called_once()


def test_report_failure_makes_the_batch_unsuccessful(offline_batch):
    csv_path, _ = offline_batch
    reports.send_automation_report.side_effect = RuntimeError("Outlook unavailable")
    assert browser.run_browser_automation(csv_path, max_rows=0) == 1
    result = pd.read_csv(next(csv_path.parent.glob("browser_results_*.csv")))
    assert result["Status"].tolist() == ["Success"]


def test_missing_deployment_settings_stop_before_first_request(offline_batch, monkeypatch):
    csv_path, _ = offline_batch
    monkeypatch.delenv("PIM_LOGIN_URL")
    with pytest.raises(ValueError, match="PIM_LOGIN_URL"):
        browser.run_browser_automation(csv_path, max_rows=0)
    browser.process_one_row.assert_not_called()
    reports.send_automation_report.assert_not_called()
