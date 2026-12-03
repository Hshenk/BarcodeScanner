import pytest
from PySide6.QtCore import Qt

from foodbank import db
from foodbank import inventory as inv
from foodbank.ui import main_window, sounds
from foodbank.ui.history_screen import HistoryScreen
from foodbank.ui.items_screen import ItemsScreen
from foodbank.ui.main_window import MainWindow
from foodbank.ui.remote_report import FILE_NAME, FOLDER_KEY
from foodbank.ui.scan_screen import Mode, ScanScreen
from foodbank.ui.stock_screen import StockScreen

CAN_BARCODE = "036000291452"


@pytest.fixture(autouse=True)
def silent(monkeypatch):
	monkeypatch.setattr(sounds, "play", lambda kind: None)


@pytest.fixture
def corn(db_conn):
	return inv.create_category(db_conn, "Canned corn", low_stock_threshold=5)


@pytest.fixture
def can(db_conn, corn):
	return inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)


@pytest.fixture
def window(qapp, db_conn):
	widget = MainWindow(db_conn)
	yield widget
	widget.close()
	widget.deleteLater()


def tab_labels(window):
	return [window.tabs.tabText(i) for i in range(window.tabs.count())]


def test_has_scan_stock_and_items_tabs(window):
	assert isinstance(window.tabs.widget(0), ScanScreen)
	assert isinstance(window.tabs.widget(1), StockScreen)
	assert isinstance(window.tabs.widget(2), ItemsScreen)
	assert isinstance(window.tabs.widget(3), HistoryScreen)
	assert window.tabs.currentWidget() is window.scan_screen
	assert window.tabs.tabBar().focusPolicy() == Qt.FocusPolicy.NoFocus
	assert "Data folder" in window.statusBar().currentMessage()


def test_stock_tab_label_shows_low_count_from_the_start(qapp, db_conn, corn):
	window = MainWindow(db_conn)  # corn: 0 in stock, warns at 5
	assert tab_labels(window) == ["Scan", "Stock (1 low)", "Items", "History"]


def test_stock_tab_label_follows_scans(db_conn, corn, can, window):
	# (corn and can come before window so they exist when the window is built)
	assert tab_labels(window)[1] == "Stock (1 low)"
	window.scan_screen.set_count(6)
	window.scan_screen.process_scan(CAN_BARCODE)
	assert tab_labels(window)[1] == "Stock"
	window.scan_screen.mode_buttons[Mode.REMOVE].click()
	window.scan_screen.process_scan(CAN_BARCODE)
	assert tab_labels(window)[1] == "Stock (1 low)"


def test_switching_to_stock_tab_refreshes_it(window, db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=40)  # changed behind the screen's back
	window.tabs.setCurrentWidget(window.stock_screen)
	assert window.stock_screen.table.item(0, 1).text() == "40"
	assert tab_labels(window)[1] == "Stock"


def test_switching_back_to_scan_tab_refreshes_recent_entries(window, db_conn, corn):
	window.tabs.setCurrentWidget(window.stock_screen)
	inv.adjust_to_count(db_conn, corn.id, 9)  # e.g. "Correct the count" on the Stock tab
	window.tabs.setCurrentWidget(window.scan_screen)
	assert window.scan_screen.recent_table.rowCount() == 1
	assert window.scan_screen.recent_table.item(0, 2).text() == "(count correction)"


def test_switching_back_to_scan_tab_focuses_scan_box(window, monkeypatch):
	focused = []
	monkeypatch.setattr(window.scan_screen, "focus_scan_box", lambda: focused.append(True))
	window.tabs.setCurrentWidget(window.stock_screen)
	window.tabs.setCurrentWidget(window.scan_screen)
	assert focused == [True]


# --- Items tab (guide 07a)


def test_items_tab_follows_scans_and_refreshes_when_shown(window, db_conn, corn, can):
	window.scan_screen.set_count(3)
	window.scan_screen.process_scan(CAN_BARCODE)
	assert window.items_screen.table.item(0, 2).text() == "3"

	inv.add_stock(db_conn, can.id, count=10)  # changed behind the screen's back
	window.tabs.setCurrentWidget(window.items_screen)
	assert window.items_screen.table.item(0, 2).text() == "13"


def test_item_count_correction_updates_the_stock_tab_label(db_conn, corn, can, window, monkeypatch):
	assert tab_labels(window)[1] == "Stock (1 low)"  # corn: 0 in stock, warns at 5
	monkeypatch.setattr(window.items_screen, "_ask_int", lambda *args: 9)
	window.items_screen.table.selectRow(0)
	window.items_screen.correct_count()
	assert tab_labels(window)[1] == "Stock"


# --- History tab (guide 07b)


def test_show_history_from_the_items_tab(window, db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=2)
	window.items_screen.refresh()
	window.items_screen.table.selectRow(0)
	window.items_screen.show_history()
	assert window.tabs.currentWidget() is window.history_screen
	assert window.history_screen.item_filter == (can.id, "Corn 15oz")
	assert window.history_screen.table.rowCount() == 1


def test_switching_to_history_refreshes_it(window, db_conn, corn, can):
	inv.add_stock(db_conn, can.id)
	window.tabs.setCurrentWidget(window.history_screen)
	assert window.history_screen.table.rowCount() == 1


def test_undo_in_history_updates_stock_and_items(db_conn, corn, can, window, monkeypatch):
	inv.add_stock(db_conn, can.id, count=6)
	window.tabs.setCurrentWidget(window.history_screen)
	window.stock_screen.refresh()
	window.items_screen.refresh()
	assert tab_labels(window)[1] == "Stock"
	monkeypatch.setattr(window.history_screen, "_confirm", lambda title, text: True)
	window.history_screen.table.selectRow(0)
	window.history_screen.toggle_undone()
	assert tab_labels(window)[1] == "Stock (1 low)"
	assert window.items_screen.table.item(0, 2).text() == "0"


# --- remote report (guide 09b)


@pytest.fixture
def report_folder(db_conn, tmp_path):
	folder = tmp_path / "Food bank report"
	folder.mkdir()
	db.set_setting(db_conn, FOLDER_KEY, str(folder))
	return folder


def test_remote_report_is_off_and_hidden_by_default(window):
	assert window.remote_report.folder() is None
	assert window.remote_status.text() == ""
	assert not window.remote_report.pending


def test_startup_schedules_a_write_when_turned_on(report_folder, window):
	assert window.remote_report.pending
	assert window.remote_status.text() == "Remote report: Not updated yet since the program started."


def test_changes_on_every_screen_schedule_a_write(window, monkeypatch):
	scheduled = []
	monkeypatch.setattr(window.remote_report, "schedule", lambda: scheduled.append(True))
	for screen in (window.scan_screen, window.stock_screen, window.items_screen, window.history_screen):
		screen.stock_changed.emit()
	assert len(scheduled) == 4


def test_status_bar_follows_the_reporter(report_folder, window):
	window.remote_report.write_now()
	assert window.remote_status.text().startswith("Remote report: Updated ")


def test_closing_writes_a_pending_report(report_folder, db_conn, corn, can, window):
	window.scan_screen.process_scan(CAN_BARCODE)
	assert window.remote_report.pending
	window.close()
	assert (report_folder / FILE_NAME).read_bytes().startswith(b"%PDF")


def test_remote_report_button_opens_the_dialog(window, monkeypatch):
	opened = []

	class FakeDialog:
		def __init__(self, reporter, parent):
			opened.append((reporter, parent))

		def exec(self):
			return 0

	monkeypatch.setattr(main_window, "RemoteReportDialog", FakeDialog)
	window.stock_screen.remote_button.click()
	assert opened == [(window.remote_report, window)]


# --- backups (guide 10)


def test_startup_makes_todays_backup_and_shows_it(window, data_dir):
	from foodbank import backup

	assert len(backup.list_backups(data_dir / "backups")) == 1
	assert window.backup_button.text().startswith("Backed up today at ")


def test_reopening_the_same_day_does_not_back_up_again(qapp, db_conn, data_dir):
	from foodbank import backup

	first = MainWindow(db_conn)
	second = MainWindow(db_conn)
	assert len(backup.list_backups(data_dir / "backups")) == 1
	for window in (first, second):
		window.deleteLater()


def test_backup_problems_turn_the_status_red(window, tmp_path):
	window.backups.set_extra_folder(tmp_path / "unplugged")
	window.backups.backup_now()
	assert window.backup_button.text().startswith("Backup problem")
	assert "color" in window.backup_button.styleSheet()


def test_closing_checks_for_a_backup(window, monkeypatch):
	checks = []
	monkeypatch.setattr(window.backups, "backup_if_needed", lambda: checks.append(True))
	window.close()
	assert checks == [True]


def test_backup_button_opens_the_dialog(window, monkeypatch):
	opened = []

	class FakeDialog:
		def __init__(self, keeper, parent):
			opened.append((keeper, parent))

		def exec(self):
			return 0

	monkeypatch.setattr(main_window, "BackupDialog", FakeDialog)
	window.backup_button.click()
	assert opened == [(window.backups, window)]
