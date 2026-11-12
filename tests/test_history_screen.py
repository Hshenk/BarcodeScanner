from datetime import date, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from foodbank import inventory as inv
from foodbank.inventory import Reason
from foodbank.ui import history_screen
from foodbank.ui.history_screen import HistoryScreen

CAN_BARCODE = "036000291452"
CASE_BARCODE = "10036000291459"
BEANS_BARCODE = "4006381333931"


def days_ago(days, time="12:00:00"):
	return f"{(date.today() - timedelta(days=days)).isoformat()} {time}"


@pytest.fixture
def stock(db_conn):
	"""Entries spread over time (all relative to today, so the period filters are predictable).

	#1 beans  +10 donation     400 days ago   note "Christmas drive"
	#2 case   +24 donation      40 days ago
	#3 can     -4 given out     10 days ago
	#4 can     -3 thrown out     today        (undone)
	#5 beans   -2 given out      today        note "Garcia family"
	"""
	corn = inv.create_category(db_conn, "Canned corn")
	beans = inv.create_category(db_conn, "Beans")
	can = inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)
	case = inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	black = inv.create_product(db_conn, BEANS_BARCODE, "Black beans", beans.id)
	entries = [
		(inv.add_stock(db_conn, black.id, count=10, note="Christmas drive"), days_ago(400)),
		(inv.add_stock(db_conn, case.id), days_ago(40)),
		(inv.remove_stock(db_conn, can.id, count=4), days_ago(10)),
		(inv.remove_stock(db_conn, can.id, count=3, reason=Reason.DISCARDED), days_ago(0, "09:00:00")),
		(inv.remove_stock(db_conn, black.id, count=2, note="Garcia family"), days_ago(0, "10:00:00")),
	]
	inv.void_transaction(db_conn, entries[3][0].id)
	for transaction, timestamp in entries:
		db_conn.execute("UPDATE transactions SET timestamp = ? WHERE id = ?", (timestamp, transaction.id))
	return {"corn": corn, "beans": beans, "can": can, "case": case, "black": black, "ids": [t.id for t, _ in entries]}


@pytest.fixture
def screen(qapp, db_conn, stock):
	widget = HistoryScreen(db_conn)
	yield widget
	widget.close()
	widget.deleteLater()


def shown_ids(screen):
	return [screen.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(screen.table.rowCount())]


def positions(stock, *numbers):
	return [stock["ids"][n - 1] for n in numbers]


def select(screen, transaction_id):
	for row in range(screen.table.rowCount()):
		if screen.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == transaction_id:
			screen.table.selectRow(row)
			return
	raise AssertionError("entry not shown")


def set_combo(box, text):
	index = box.findText(text)
	assert index >= 0, f"{text!r} not in combo box"
	box.setCurrentIndex(index)


# --- display and filters


def test_defaults_to_last_30_days_newest_first(screen, stock):
	assert screen.period_box.currentText() == "Last 30 days"
	assert shown_ids(screen) == positions(stock, 5, 4, 3)


def test_row_contents(screen, stock):
	table = screen.table
	assert [table.item(0, c).text() for c in range(1, 6)] == ["-2", "Black beans", "Beans", "Given out", "Garcia family"]
	assert table.item(0, 0).text() == days_ago(0, "10:00:00")[:16]
	assert table.item(1, 4).text() == "Thrown out (undone)"
	assert table.item(1, 2).font().strikeOut()
	assert table.item(2, 1).foreground().color() == QColor("#b02a37")


def test_summary_totals_ignore_undone_entries(screen):
	assert screen.summary_label.text().startswith("3 entries")
	assert "Added: 0" in screen.summary_label.text()
	assert "Removed: 6" in screen.summary_label.text()


@pytest.mark.parametrize(
	"period, expected",
	[("Today", (5, 4)), ("Last 7 days", (5, 4)), ("Last 30 days", (5, 4, 3)), ("Last 12 months", (5, 4, 3, 2)), ("All time", (5, 4, 3, 2, 1))],
)
def test_period_filter(screen, stock, period, expected):
	set_combo(screen.period_box, period)
	assert shown_ids(screen) == positions(stock, *expected)


def test_category_filter_lists_every_category(screen, stock):
	assert [screen.category_box.itemText(i) for i in range(screen.category_box.count())] == ["All categories", "Beans", "Canned corn"]
	set_combo(screen.period_box, "All time")
	set_combo(screen.category_box, "Beans")
	assert shown_ids(screen) == positions(stock, 5, 1)


def test_archived_categories_are_marked_and_kept_selected(screen, db_conn, stock):
	set_combo(screen.category_box, "Beans")
	inv.adjust_to_count(db_conn, stock["beans"].id, 0)
	inv.archive_category(db_conn, stock["beans"].id)
	screen.refresh()
	assert screen.category_box.currentText() == "Beans (archived)"


def test_reason_filter(screen, stock):
	set_combo(screen.period_box, "All time")
	set_combo(screen.reason_box, "Donation")
	assert shown_ids(screen) == positions(stock, 2, 1)


def test_search_matches_items_categories_and_notes(screen, stock):
	set_combo(screen.period_box, "All time")
	screen.search_box.setText("christmas")
	assert shown_ids(screen) == positions(stock, 1)
	screen.search_box.setText("canned")
	assert shown_ids(screen) == positions(stock, 4, 3, 2)


def test_hide_undone_entries(screen, stock):
	screen.show_undone_check.setChecked(False)
	assert shown_ids(screen) == positions(stock, 5, 3)


def test_row_limit_is_reported(screen, stock, monkeypatch):
	monkeypatch.setattr(history_screen, "MAX_ROWS", 2)
	screen.refresh()
	assert screen.table.rowCount() == 2
	assert screen.summary_label.text().startswith("Showing the newest 2 of 3 entries")
	assert "Removed: 6" in screen.summary_label.text()  # totals still cover every matching entry


# --- one item's history


def test_show_item_filters_to_it_and_its_cases_for_all_time(screen, stock):
	screen.show_item(stock["can"].id, "Corn 15oz")
	assert screen.period_box.currentText() == "All time"
	assert not screen.item_filter_bar.isHidden()
	assert "Corn 15oz" in screen.item_filter_label.text()
	assert shown_ids(screen) == positions(stock, 4, 3, 2)

	screen.clear_item_filter()
	assert screen.item_filter_bar.isHidden()
	assert shown_ids(screen) == positions(stock, 5, 4, 3, 2, 1)


# --- undo and bring back


def test_button_follows_the_selection(screen, stock):
	assert not screen.undo_button.isEnabled()
	select(screen, stock["ids"][2])
	assert screen.undo_button.text() == "Undo this entry"
	select(screen, stock["ids"][3])
	assert screen.undo_button.text() == "Bring this entry back"


def test_undo_an_entry(screen, db_conn, stock, monkeypatch):
	asked = []
	monkeypatch.setattr(screen, "_confirm", lambda title, text: asked.append(text) or True)
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	select(screen, stock["ids"][2])
	screen.undo_button.click()

	assert "-4  Corn 15oz  (Given out)" in asked[0]
	assert inv.get_transaction(db_conn, stock["ids"][2]).voided is True
	assert screen.status_label.text() == "Undone: -4  Corn 15oz  (Given out)"
	assert screen.selected_transaction_id() == stock["ids"][2]
	assert screen.undo_button.text() == "Bring this entry back"
	assert changes == [True]


def test_bring_an_entry_back(screen, db_conn, stock, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: True)
	select(screen, stock["ids"][3])
	screen.toggle_undone()
	assert inv.get_transaction(db_conn, stock["ids"][3]).voided is False
	assert screen.status_label.text().startswith("Brought back:")
	assert inv.get_item_stock(db_conn, stock["can"].id) == 24 - 4 - 3


def test_cancelled_undo_changes_nothing(screen, db_conn, stock, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: False)
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	select(screen, stock["ids"][2])
	screen.toggle_undone()
	assert inv.get_transaction(db_conn, stock["ids"][2]).voided is False
	assert changes == []


def test_undo_without_selection_does_nothing(screen, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: pytest.fail("should not ask"))
	screen.toggle_undone()
