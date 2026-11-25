import re
import time

import pytest
from PySide6.QtTest import QTest

from foodbank import db
from foodbank import inventory as inv
from foodbank.ui import remote_report
from foodbank.ui.remote_report import FILE_NAME, FOLDER_KEY, RemoteReportDialog, RemoteReporter


@pytest.fixture
def stock(db_conn):
	corn = inv.create_category(db_conn, "Canned corn", low_stock_threshold=5)
	can = inv.create_product(db_conn, "036000291452", "Corn 15oz", corn.id)
	inv.add_stock(db_conn, can.id, count=12)
	return {"corn": corn, "can": can}


@pytest.fixture
def folder(tmp_path):
	path = tmp_path / "OneDrive" / "Food bank report"
	path.mkdir(parents=True)
	return path


@pytest.fixture
def make_reporter(qapp, db_conn):
	reporters = []

	def make(delay_ms=60_000):
		reporter = RemoteReporter(db_conn, delay_ms=delay_ms)
		reporters.append(reporter)
		return reporter

	yield make
	for reporter in reporters:
		reporter._timer.stop()
		reporter.deleteLater()


def statuses(reporter):
	seen = []
	reporter.status_changed.connect(seen.append)
	return seen


def wait_for(condition, timeout=3.0):
	deadline = time.monotonic() + timeout
	while not condition():
		if time.monotonic() > deadline:
			raise AssertionError("timed out")
		QTest.qWait(10)


def is_pdf(path):
	return path.read_bytes().startswith(b"%PDF")


# --- the folder setting


def test_off_by_default(make_reporter):
	reporter = make_reporter()
	assert reporter.folder() is None
	assert reporter.status == "Off."


def test_set_and_clear_folder(make_reporter, db_conn, folder):
	reporter = make_reporter()
	reporter.set_folder(folder)
	assert reporter.folder() == folder
	assert db.get_setting(db_conn, FOLDER_KEY) == str(folder)
	assert make_reporter().status == "Not updated yet since the program started."

	seen = statuses(reporter)
	reporter.set_folder(None)
	assert reporter.folder() is None
	assert seen == ["Off."]


# --- writing


def test_write_now_saves_the_stock_report(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	seen = statuses(reporter)

	assert reporter.write_now() is True

	target = folder / FILE_NAME
	assert is_pdf(target)
	assert re.fullmatch(r"Updated \d{4}-\d{2}-\d{2} \d{2}:\d{2}\.", reporter.status)
	assert seen == [reporter.status]
	assert [p.name for p in folder.iterdir()] == [FILE_NAME]  # no temporary file left behind


def test_write_now_replaces_the_old_report(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	(folder / FILE_NAME).write_bytes(b"old report")
	reporter.write_now()
	assert is_pdf(folder / FILE_NAME)


def test_write_when_off_does_nothing(make_reporter, tmp_path):
	reporter = make_reporter()
	assert reporter.write_now() is False
	assert reporter.status == "Off."


def test_missing_folder_is_reported_not_raised(make_reporter, folder, caplog):
	reporter = make_reporter()
	reporter.set_folder(folder / "deleted")
	assert reporter.write_now() is False
	assert reporter.status.startswith("Couldn't update at ")
	assert "can't be found" in reporter.status
	assert "try again" in reporter.status
	assert "Couldn't write the remote report" in caplog.text


def test_unwritable_target_is_reported_and_cleaned_up(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	(folder / FILE_NAME).mkdir()  # a folder where the file should go: replacing it fails, like a locked file
	assert reporter.write_now() is False
	assert reporter.status.startswith("Couldn't update at ")
	assert sorted(p.name for p in folder.iterdir()) == [FILE_NAME]  # the temporary file was removed


def test_failure_then_success(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	(folder / FILE_NAME).mkdir()
	reporter.write_now()
	(folder / FILE_NAME).rmdir()
	assert reporter.write_now() is True
	assert reporter.status.startswith("Updated")


# --- when to write


def test_schedule_does_nothing_when_off(make_reporter):
	reporter = make_reporter()
	reporter.schedule()
	assert not reporter.pending


def test_schedule_starts_the_timer_once_without_restarting_it(make_reporter, folder):
	reporter = make_reporter(delay_ms=60_000)
	reporter.set_folder(folder)
	reporter.schedule()
	assert reporter.pending
	QTest.qWait(50)
	before = reporter._timer.remainingTime()
	reporter.schedule()  # another change soon after: the timer keeps counting down
	assert reporter._timer.remainingTime() <= before


def test_timer_writes_the_report(make_reporter, folder, stock):
	reporter = make_reporter(delay_ms=20)
	reporter.set_folder(folder)
	reporter.schedule()
	wait_for(lambda: (folder / FILE_NAME).exists())
	assert not reporter.pending
	assert reporter.status.startswith("Updated")


def test_write_now_cancels_a_pending_write(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	reporter.schedule()
	reporter.write_now()
	assert not reporter.pending


def test_write_pending_only_writes_when_something_is_waiting(make_reporter, folder, stock):
	reporter = make_reporter()
	reporter.set_folder(folder)
	reporter.write_pending()
	assert not (folder / FILE_NAME).exists()
	reporter.schedule()
	reporter.write_pending()
	assert (folder / FILE_NAME).exists()
	assert not reporter.pending


def test_turning_off_cancels_a_pending_write(make_reporter, folder):
	reporter = make_reporter()
	reporter.set_folder(folder)
	reporter.schedule()
	reporter.set_folder(None)
	assert not reporter.pending


# --- the settings dialog


@pytest.fixture
def dialog(make_reporter):
	reporter = make_reporter()
	widget = RemoteReportDialog(reporter)
	yield widget
	widget.deleteLater()


def test_dialog_when_off(dialog):
	assert "Off." in dialog.folder_label.text()
	assert not dialog.off_button.isEnabled()
	assert not dialog.write_button.isEnabled()
	assert not dialog.close_button.autoDefault()


def test_choose_folder_writes_straight_away(dialog, folder, stock, monkeypatch):
	monkeypatch.setattr(dialog, "_ask_folder", lambda: folder)
	dialog.choose_button.click()
	assert dialog.reporter.folder() == folder
	assert (folder / FILE_NAME).exists()
	assert str(folder) in dialog.folder_label.text()
	assert dialog.status_label.text().startswith("Updated")
	assert dialog.off_button.isEnabled() and dialog.write_button.isEnabled()


def test_cancelled_folder_choice_changes_nothing(dialog, monkeypatch):
	monkeypatch.setattr(dialog, "_ask_folder", lambda: None)
	dialog.choose_folder()
	assert dialog.reporter.folder() is None


def test_dialog_shows_failures_in_red(dialog, folder, monkeypatch):
	monkeypatch.setattr(dialog, "_ask_folder", lambda: folder / "not there")
	dialog.choose_folder()
	assert dialog.status_label.text().startswith("Couldn't")
	assert remote_report.RED in dialog.status_label.styleSheet()


def test_update_now_and_turn_off_buttons(dialog, folder, stock):
	dialog.reporter.set_folder(folder)
	dialog.write_button.click()
	assert (folder / FILE_NAME).exists()
	dialog.off_button.click()
	assert dialog.reporter.folder() is None
	assert "Off." in dialog.folder_label.text()


def test_choosing_a_folder_announces_the_new_state(make_reporter, folder):
	reporter = make_reporter()
	seen = statuses(reporter)
	reporter.set_folder(folder)
	assert seen == ["Folder chosen. Not updated yet."]
