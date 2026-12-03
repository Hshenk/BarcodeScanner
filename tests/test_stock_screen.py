import re

import pytest
from PySide6.QtCore import Qt

from foodbank import db, reports
from foodbank import inventory as inv
from foodbank.inventory import Reason
from foodbank.ui.report_documents import ReportChoice
from foodbank.ui.stock_screen import LIGHT_ORANGE, StockScreen

CORN_BARCODE = "036000291452"
BEANS_BARCODE = "4006381333931"


@pytest.fixture
def stock(db_conn):
	"""Four categories in different states.

	Pasta:       120 in stock, no warning level            -> OK
	Canned corn:   8 in stock, warns at 30                 -> running low
	Beans:        -3 in stock                              -> below zero
	Cereal:       44 in stock, warns at 20                 -> OK
	"""
	categories = {
		"Pasta": inv.create_category(db_conn, "Pasta"),
		"Canned corn": inv.create_category(db_conn, "Canned corn", low_stock_threshold=30),
		"Beans": inv.create_category(db_conn, "Beans"),
		"Cereal": inv.create_category(db_conn, "Cereal", low_stock_threshold=20),
	}
	for name, count in [("Pasta", 120), ("Canned corn", 8), ("Cereal", 44)]:
		inv.adjust_to_count(db_conn, categories[name].id, count)
	beans = inv.create_product(db_conn, BEANS_BARCODE, "Black beans", categories["Beans"].id)
	inv.remove_stock(db_conn, beans.id, count=3)
	return categories


@pytest.fixture
def screen(qapp, db_conn, stock):
	widget = StockScreen(db_conn)
	yield widget
	widget.close()
	widget.deleteLater()


def rows(screen):
	table = screen.table
	return [[table.item(row, column).text() for column in range(table.columnCount())] for row in range(table.rowCount())]


def names(screen):
	return [row[0] for row in rows(screen)]


def select(screen, name):
	for row in range(screen.table.rowCount()):
		if screen.table.item(row, 0).text() == name:
			screen.table.selectRow(row)
			return
	raise AssertionError(f"{name} is not shown")


def answer(monkeypatch, screen, **answers):
	"""Replace the screen's dialog methods with fixed answers, recording what was asked."""
	asked = []
	for method, value in answers.items():
		def fake(*args, _method=method, _value=value):
			asked.append((_method, args))
			return _value

		monkeypatch.setattr(screen, method, fake)
	return asked


# --- display


def test_problems_first_then_alphabetical(screen):
	assert rows(screen) == [
		["Beans", "-3", "—", "Below zero: count it", "—"],  # last column: no predictions without a week of history
		["Canned corn", "8", "30", "Running low", "—"],
		["Cereal", "44", "20", "OK", "—"],
		["Pasta", "120", "—", "OK", "—"],
	]


def test_summary_counts_categories_needing_attention(screen):
	assert screen.summary_label.text() == "2 categories need attention"


def test_summary_when_nothing_is_low(qapp, db_conn):
	inv.create_category(db_conn, "Pasta")
	screen = StockScreen(db_conn)
	assert screen.summary_label.text() == "Nothing is running low"


def test_summary_singular(screen, db_conn, stock):
	inv.adjust_to_count(db_conn, stock["Beans"].id, 10)
	screen.refresh()
	assert screen.summary_label.text() == "1 category needs attention"


def test_rows_needing_attention_are_highlighted(screen):
	assert screen.table.item(0, 0).background().color().name() == LIGHT_ORANGE
	assert screen.table.item(1, 2).background().color().name() == LIGHT_ORANGE
	assert screen.table.item(2, 0).background().style() == Qt.BrushStyle.NoBrush


def test_attention_count_signal(screen):
	counts = []
	screen.attention_count_changed.connect(counts.append)
	screen.refresh()
	assert counts == [2]


def test_search_filters_without_losing_data(screen):
	screen.search_box.setText("C")
	assert names(screen) == ["Canned corn", "Cereal"]
	screen.search_box.setText("CORN")
	assert names(screen) == ["Canned corn"]
	screen.search_box.clear()
	assert len(names(screen)) == 4


def test_archived_categories_only_with_checkbox(screen, db_conn, stock):
	inv.adjust_to_count(db_conn, stock["Pasta"].id, 0)
	inv.archive_category(db_conn, stock["Pasta"].id)
	screen.refresh()
	assert "Pasta" not in names(screen)

	screen.show_archived_check.setChecked(True)
	assert names(screen)[-1] == "Pasta"
	assert rows(screen)[-1][3] == "Archived"


# --- selection and buttons


def test_buttons_need_a_selection(screen):
	assert not screen.threshold_button.isEnabled()
	select(screen, "Cereal")
	assert screen.threshold_button.isEnabled()
	assert screen.merge_button.isEnabled()
	assert screen.archive_button.text() == "Archive"


def test_selection_survives_refresh_and_reordering(screen, db_conn, stock):
	select(screen, "Cereal")
	inv.set_low_stock_threshold(db_conn, stock["Cereal"].id, 50)  # Cereal moves up to the "low" group
	screen.refresh()
	assert names(screen)[:3] == ["Beans", "Canned corn", "Cereal"]
	assert screen.selected_level().name == "Cereal"


def test_selection_survives_filtering(screen):
	select(screen, "Cereal")
	screen.search_box.setText("ce")
	assert screen.selected_level().name == "Cereal"
	screen.search_box.setText("pasta")
	assert screen.selected_level() is None
	assert not screen.threshold_button.isEnabled()


# --- set warning level


def test_set_warning_level(screen, db_conn, stock, monkeypatch):
	asked = answer(monkeypatch, screen, _ask_int=50)
	select(screen, "Cereal")
	screen.threshold_button.click()

	assert asked[0][1][2] == 20  # the dialog starts at the current level
	assert inv.get_category(db_conn, stock["Cereal"].id).low_stock_threshold == 50
	assert "running low at 50 or fewer" in screen.status_label.text()
	assert screen.selected_level().name == "Cereal"
	assert screen.summary_label.text() == "3 categories need attention"


def test_set_warning_level_to_zero(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_int=0)
	select(screen, "Canned corn")
	screen.set_warning_level()
	assert "never show as running low" in screen.status_label.text()
	assert inv.get_category(db_conn, stock["Canned corn"].id).low_stock_threshold == 0


def test_cancelled_warning_level_changes_nothing(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_int=None)
	select(screen, "Cereal")
	screen.set_warning_level()
	assert inv.get_category(db_conn, stock["Cereal"].id).low_stock_threshold == 20
	assert screen.status_label.text() == ""


def test_double_click_opens_warning_level(screen, monkeypatch):
	asked = answer(monkeypatch, screen, _ask_int=None)
	select(screen, "Pasta")
	screen.table.itemDoubleClicked.emit(screen.table.item(3, 0))
	assert asked[0][0] == "_ask_int"


# --- correct the count


def test_correct_count(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_int=12)
	select(screen, "Beans")
	screen.count_button.click()

	assert inv.get_stock(db_conn, stock["Beans"].id) == 12
	assert screen.status_label.text() == 'Count for "Beans" changed from -3 to 12.'
	entry = inv.list_recent_transactions(db_conn)[0]
	assert (entry.reason, entry.quantity, entry.note) == (Reason.ADJUSTMENT, 15, "Shelf count")


def test_correct_count_dialog_starts_at_zero_when_below_zero(screen, monkeypatch):
	asked = answer(monkeypatch, screen, _ask_int=None)
	select(screen, "Beans")
	screen.correct_count()
	assert asked[0][1][2] == 0


def test_correct_count_when_already_right(screen, db_conn, monkeypatch):
	answer(monkeypatch, screen, _ask_int=44)
	select(screen, "Cereal")
	before = len(inv.list_recent_transactions(db_conn))
	screen.correct_count()
	assert "already 44" in screen.status_label.text()
	assert len(inv.list_recent_transactions(db_conn)) == before


# --- rename


def test_rename(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_text="Breakfast cereal")
	select(screen, "Cereal")
	screen.rename_button.click()
	assert inv.get_category(db_conn, stock["Cereal"].id).name == "Breakfast cereal"
	assert screen.status_label.text() == 'Renamed "Cereal" to "Breakfast cereal".'
	assert screen.selected_level().name == "Breakfast cereal"


def test_rename_conflict_shows_error(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_text="pasta")
	select(screen, "Cereal")
	screen.rename()
	assert "use Merge" in screen.status_label.text()
	assert inv.get_category(db_conn, stock["Cereal"].id).name == "Cereal"


# --- merge


def test_merge(screen, db_conn, stock, monkeypatch):
	asked = answer(monkeypatch, screen, _ask_choice="Canned corn", _confirm=True)
	select(screen, "Beans")
	screen.merge_button.click()

	choices = asked[0][1][2]
	assert choices == ["Canned corn", "Cereal", "Pasta"]  # every other category, not Beans itself
	confirm_text = asked[1][1][1]
	assert "Beans" in confirm_text and "can't be undone" in confirm_text
	assert inv.get_stock(db_conn, stock["Canned corn"].id) == 5
	assert "Beans" not in names(screen)
	assert screen.status_label.text() == 'Merged "Beans" into "Canned corn", which now has 5 in stock.'
	assert screen.selected_level().name == "Canned corn"


def test_merge_cancelled_at_confirmation(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _ask_choice="Pasta", _confirm=False)
	select(screen, "Beans")
	screen.merge()
	assert "Beans" in names(screen)
	assert inv.get_stock(db_conn, stock["Pasta"].id) == 120


def test_merge_cancelled_at_choice(screen, monkeypatch):
	asked = answer(monkeypatch, screen, _ask_choice=None, _confirm=True)
	select(screen, "Beans")
	screen.merge()
	assert [method for method, args in asked] == ["_ask_choice"]


def test_merge_with_no_other_category(qapp, db_conn, monkeypatch):
	inv.create_category(db_conn, "Only one")
	screen = StockScreen(db_conn)
	asked = answer(monkeypatch, screen, _ask_choice="x", _confirm=True)
	select(screen, "Only one")
	screen.merge()
	assert asked == []
	assert "no other category" in screen.status_label.text()


# --- archive / restore


def test_archive_with_stock_shows_error(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _confirm=True)
	select(screen, "Cereal")
	screen.archive_button.click()
	assert "still shows 44 in stock" in screen.status_label.text()
	assert inv.get_category(db_conn, stock["Cereal"].id).archived is False


def test_archive_and_restore(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _confirm=True)
	inv.adjust_to_count(db_conn, stock["Cereal"].id, 0)
	screen.refresh()
	select(screen, "Cereal")

	screen.archive_button.click()
	assert inv.get_category(db_conn, stock["Cereal"].id).archived is True
	assert "Cereal" not in names(screen)
	assert "Archived" in screen.status_label.text()

	screen.show_archived_check.setChecked(True)
	select(screen, "Cereal")
	assert screen.archive_button.text() == "Restore"
	screen.archive_button.click()
	assert inv.get_category(db_conn, stock["Cereal"].id).archived is False
	assert screen.status_label.text() == 'Restored "Cereal".'


def test_archive_cancelled(screen, db_conn, stock, monkeypatch):
	answer(monkeypatch, screen, _confirm=False)
	inv.adjust_to_count(db_conn, stock["Cereal"].id, 0)
	screen.refresh()
	select(screen, "Cereal")
	screen.toggle_archived()
	assert inv.get_category(db_conn, stock["Cereal"].id).archived is False


# --- actions without a selection do nothing


@pytest.mark.parametrize("action", ["set_warning_level", "correct_count", "rename", "merge", "toggle_archived"])
def test_actions_without_selection_do_nothing(screen, monkeypatch, action):
	asked = answer(monkeypatch, screen, _ask_int=1, _ask_text="x", _ask_choice="Pasta", _confirm=True)
	getattr(screen, action)()
	assert asked == []


# --- printouts (guide 09a)


@pytest.fixture
def previews(screen, monkeypatch):
	shown = []
	monkeypatch.setattr(screen, "_preview", shown.append)
	return shown


def test_printout_buttons_need_no_selection(screen):
	for button in (screen.menu_button, screen.report_button, screen.export_button):
		assert button.isEnabled()


def test_print_menu_uses_and_remembers_the_options(screen, db_conn, previews, monkeypatch):
	asked = []
	monkeypatch.setattr(screen, "_ask_menu_options", lambda by_items, limited: asked.append((by_items, limited)) or (False, True))
	screen.menu_button.click()
	assert asked == [(False, True)]  # the defaults
	document = previews[0]
	assert [line.text for line in document.lines] == ["Canned corn", "Cereal", "Pasta"]  # what has stock
	assert [line.limited for line in document.lines] == [True, False, False]

	monkeypatch.setattr(screen, "_ask_menu_options", lambda by_items, limited: asked.append((by_items, limited)) or (True, False))
	screen.print_menu()
	assert reports.get_menu_options(db_conn) == (True, False)
	screen.print_menu()
	assert asked[-1] == (True, False)  # the dialog opened with the remembered choices


def test_cancelled_menu_prints_and_saves_nothing(screen, db_conn, previews, monkeypatch):
	monkeypatch.setattr(screen, "_ask_menu_options", lambda by_items, limited: None)
	screen.print_menu()
	assert previews == []
	assert db.get_setting(db_conn, reports.MENU_STYLE_KEY) is None


def test_print_stock_report(screen, previews, monkeypatch):
	monkeypatch.setattr(screen, "_ask_report_choice", lambda: ReportChoice("stock", 0, 0))
	screen.report_button.click()
	document = previews[0]
	assert [table.title for table in document.tables] == ["Categories", "Items"]
	assert document.title == "Stock report"
	assert re.fullmatch(r"As of \d{4}-\d{2}-\d{2} \d{2}:\d{2}", document.subheading)
	assert [row.cells[0] for row in document.tables[0].rows] == ["Beans", "Canned corn", "Cereal", "Pasta"]


def test_export_excel(screen, tmp_path, monkeypatch):
	path = tmp_path / "stock.csv"
	suggested = []
	monkeypatch.setattr(screen, "_ask_save_path", lambda default: suggested.append(default) or path)
	screen.export_button.click()
	assert suggested[0].name.startswith("Food bank stock ") and suggested[0].suffix == ".csv"
	assert path.exists()
	assert "Saved" in screen.status_label.text() and str(path) in screen.status_label.text()


def test_export_cancelled(screen, monkeypatch):
	monkeypatch.setattr(screen, "_ask_save_path", lambda default: None)
	screen.export_excel()
	assert screen.status_label.text() == ""


def test_export_failure_explains_what_to_do(screen, tmp_path, monkeypatch):
	monkeypatch.setattr(screen, "_ask_save_path", lambda default: tmp_path / "missing folder" / "stock.csv")
	screen.export_excel()
	assert "Couldn't save the file" in screen.status_label.text()
	assert "close it there" in screen.status_label.text()


# --- remote report support (guide 09b)


def test_successful_changes_announce_stock_changed(screen, monkeypatch):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	answer(monkeypatch, screen, _ask_int=50)
	select(screen, "Cereal")
	screen.set_warning_level()
	assert changes == [True]


def test_cancelled_or_failed_changes_do_not_announce(screen, monkeypatch):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	answer(monkeypatch, screen, _ask_int=None, _ask_text="pasta")
	select(screen, "Cereal")
	screen.set_warning_level()  # cancelled
	screen.rename()  # fails: name taken
	assert changes == []


def test_remote_report_button_asks_the_main_window(screen):
	requests = []
	screen.remote_report_requested.connect(lambda: requests.append(True))
	assert screen.remote_button.isEnabled()
	screen.remote_button.click()
	assert requests == [True]


# --- predictions and the report choice (guide 11)


def test_report_button_says_print_report(screen):
	assert screen.report_button.text() == "Print report…"


def test_cancelled_report_choice_prints_nothing(screen, previews, monkeypatch):
	monkeypatch.setattr(screen, "_ask_report_choice", lambda: None)
	screen.print_report()
	assert previews == []


@pytest.mark.parametrize("kind, heading", [("month", "Monthly report: March 2026"), ("year", "Yearly report: 2026")])
def test_period_reports(screen, previews, monkeypatch, kind, heading):
	monkeypatch.setattr(screen, "_ask_report_choice", lambda: ReportChoice(kind, 2026, 3))
	screen.print_report()
	document = previews[0]
	assert document.title.startswith(heading)
	titles = [table.title for table in document.tables]
	assert titles[:2] == ["Summary", "By category"]
	assert ("By month" in titles) == (kind == "year")


def give_history(db_conn, stock, days_back, removed_per_day):
	"""Spread daily removals from Pasta (which has no warning level) over the last `days_back` days."""
	from datetime import datetime, timedelta

	spaghetti = inv.register_product(db_conn, "FB00009", "Spaghetti", "Pasta")
	for days_ago in range(days_back):
		t = inv.remove_stock(db_conn, spaghetti.id, count=removed_per_day)
		stamp = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
		db_conn.execute("UPDATE transactions SET timestamp = ? WHERE id = ?", (stamp, t.id))
	inv.adjust_to_count(db_conn, stock["Pasta"].id, 12)  # leaves 12 on the shelf


def test_predictions_column_and_early_warning(qapp, db_conn, stock):
	give_history(db_conn, stock, days_back=28, removed_per_day=3)  # 3 a day; 12 left -> 4 days
	screen = StockScreen(db_conn)
	row = [r for r in rows(screen) if r[0] == "Pasta"][0]
	assert row[3:] == ["Runs out within a week", "About 4 days"]
	assert [r[0] for r in rows(screen)][:3] == ["Beans", "Canned corn", "Pasta"]  # problems first
	assert screen.summary_label.text() == "3 categories need attention"
	index = [r[0] for r in rows(screen)].index("Pasta")
	assert screen.table.item(index, 0).background().color().name() == LIGHT_ORANGE


def test_attention_signal_counts_predictions(qapp, db_conn, stock):
	give_history(db_conn, stock, days_back=28, removed_per_day=3)
	screen = StockScreen(db_conn)
	counts = []
	screen.attention_count_changed.connect(counts.append)
	screen.refresh()
	assert counts == [3]
