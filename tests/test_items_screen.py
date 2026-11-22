import pytest
from PySide6.QtGui import QColor

from foodbank import inventory as inv
from foodbank.inventory import Reason
from foodbank.ui.common import RED
from foodbank.ui.items_screen import CORRECTIONS_TEXT, ItemsScreen

CAN_BARCODE = "036000291452"
CASE_BARCODE = "10036000291459"
BEANS_BARCODE = "4006381333931"
RICE_BARCODE = "20036000291456"


@pytest.fixture
def stock(db_conn):
	"""Canned corn: a can (+ linked case of 24) and a store-brand can; Beans: one item below zero.

	Corn 15oz:          one case in (+24), 4 out          ->  20
	Store brand corn:   3 in                              ->   3
	Canned corn corrections for the whole category: -2
	Black beans:        2 out                             ->  -2
	"""
	corn = inv.create_category(db_conn, "Canned corn")
	beans = inv.create_category(db_conn, "Beans")
	can = inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)
	case = inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	store = inv.create_product(db_conn, "00012345678905", "Store brand corn", corn.id)
	black = inv.create_product(db_conn, BEANS_BARCODE, "Black beans", beans.id)
	inv.add_stock(db_conn, case.id)
	inv.remove_stock(db_conn, can.id, count=4)
	inv.add_stock(db_conn, store.id, count=3)
	inv.adjust_to_count(db_conn, corn.id, 21)  # 23 -> 21: a whole-category correction of -2
	inv.remove_stock(db_conn, black.id, count=2)
	return {"corn": corn, "beans": beans, "can": can, "case": case, "store": store, "black": black}


@pytest.fixture
def screen(qapp, db_conn, stock):
	widget = ItemsScreen(db_conn)
	yield widget
	widget.close()
	widget.deleteLater()


def rows(screen):
	table = screen.table
	return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


def select(screen, text):
	for row in range(screen.table.rowCount()):
		if screen.table.item(row, 0).text() == text:
			screen.table.selectRow(row)
			return
	raise AssertionError(f"{text} is not shown")


@pytest.fixture
def answer_int(monkeypatch, screen):
	asked = []

	def install(value):
		def fake(title, label, start, minimum, maximum):
			asked.append((label, start))
			return value

		monkeypatch.setattr(screen, "_ask_int", fake)
		return asked

	return install


# --- display


def test_items_grouped_by_category_with_corrections_line(screen):
	assert rows(screen) == [
		["Black beans", "Beans", "-2", "", "4006381333931"],
		["Corn 15oz", "Canned corn", "20", "24", "0036000291452"],
		["Store brand corn", "Canned corn", "3", "", "0012345678905"],
		[CORRECTIONS_TEXT, "Canned corn", "-2", "", ""],
	]


def test_items_plus_corrections_match_the_category_count(screen, db_conn, stock):
	corn_rows = [int(row[2]) for row in rows(screen) if row[1] == "Canned corn"]
	assert sum(corn_rows) == inv.get_stock(db_conn, stock["corn"].id) == 21


def test_summary_counts_items_only(screen):
	assert screen.summary_label.text() == "3 items"


def test_corrections_row_is_gray_italic_and_negative_items_red(screen):
	corrections = screen.table.item(3, 0)
	assert corrections.font().italic()
	assert corrections.foreground().color() == QColor("gray")
	assert screen.table.item(0, 2).foreground().color() == QColor(RED)


@pytest.mark.parametrize(
	"search, expected",
	[
		("corn", ["Corn 15oz", "Store brand corn", CORRECTIONS_TEXT]),
		("BEANS", ["Black beans"]),
		("brand", ["Store brand corn"]),
		(CAN_BARCODE, ["Corn 15oz"]),  # a 12-digit scan matches the stored 13-digit barcode
		("", ["Black beans", "Corn 15oz", "Store brand corn", CORRECTIONS_TEXT]),
	],
)
def test_search(screen, search, expected):
	screen.search_box.setText(search)
	assert [row[0] for row in rows(screen)] == expected


def test_archived_categories_only_with_checkbox(screen, db_conn, stock):
	inv.adjust_item_to_count(db_conn, stock["black"].id, 0)  # brings the item and its category to 0
	inv.archive_category(db_conn, stock["beans"].id)
	screen.refresh()
	assert "Black beans" not in [row[0] for row in rows(screen)]
	screen.show_archived_check.setChecked(True)
	assert rows(screen)[0][:3] == ["Black beans", "Beans", "0"]
	assert screen.table.item(0, 0).foreground().color() == QColor("gray")


def test_item_with_no_entries_shows_zero(qapp, db_conn):
	pasta = inv.create_category(db_conn, "Pasta")
	inv.create_product(db_conn, RICE_BARCODE, "Spaghetti", pasta.id)
	assert rows(ItemsScreen(db_conn)) == [["Spaghetti", "Pasta", "0", "", RICE_BARCODE]]


# --- selection and actions


def test_button_needs_an_item_row(screen):
	assert not screen.count_button.isEnabled()
	select(screen, CORRECTIONS_TEXT)
	assert screen.selected_item() is None
	assert not screen.count_button.isEnabled()
	select(screen, "Corn 15oz")
	assert screen.count_button.isEnabled()


def test_correct_item_count(screen, db_conn, stock, answer_int):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	asked = answer_int(30)
	select(screen, "Corn 15oz")
	screen.count_button.click()

	assert asked[0][1] == 20
	assert "a full case of 24 counts as 24" in asked[0][0]
	assert inv.get_item_stock(db_conn, stock["can"].id) == 30
	entry = inv.list_recent_transactions(db_conn)[0]
	assert (entry.reason, entry.quantity, entry.product_id, entry.note) == (Reason.ADJUSTMENT, 10, stock["can"].id, "Shelf count")
	assert screen.status_label.text() == 'Count for "Corn 15oz" changed from 20 to 30.'
	assert screen.selected_item().name == "Corn 15oz"
	assert rows(screen)[1][2] == "30"
	assert changes == [True]


def test_correct_count_starts_at_zero_when_below_zero(screen, answer_int):
	asked = answer_int(None)
	select(screen, "Black beans")
	screen.correct_count()
	assert asked[0][1] == 0


def test_correct_count_when_already_right(screen, db_conn, answer_int):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	answer_int(3)
	select(screen, "Store brand corn")
	before = len(inv.list_recent_transactions(db_conn))
	screen.correct_count()
	assert "already 3" in screen.status_label.text()
	assert len(inv.list_recent_transactions(db_conn)) == before
	assert changes == []


def test_cancelled_count_changes_nothing(screen, db_conn, answer_int):
	answer_int(None)
	select(screen, "Corn 15oz")
	before = len(inv.list_recent_transactions(db_conn))
	screen.correct_count()
	assert len(inv.list_recent_transactions(db_conn)) == before
	assert screen.status_label.text() == ""


def test_double_click_opens_correct_count(screen, answer_int):
	asked = answer_int(None)
	select(screen, "Store brand corn")
	screen.table.itemDoubleClicked.emit(screen.table.item(2, 0))
	assert len(asked) == 1


# --- Edit item and Show history (guide 07b)


def test_edit_and_history_buttons_need_an_item_row(screen):
	assert not screen.edit_button.isEnabled()
	assert not screen.history_button.isEnabled()
	select(screen, CORRECTIONS_TEXT)
	assert not screen.edit_button.isEnabled()
	select(screen, "Corn 15oz")
	assert screen.edit_button.isEnabled()
	assert screen.history_button.isEnabled()


def test_edit_item_saves_and_refreshes(screen, db_conn, stock, monkeypatch):
	opened = []
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))

	def fake_editor(product_id):
		opened.append(product_id)
		inv.update_product(db_conn, product_id, "Store brand sweet corn", "Beans", 1, None)
		return True

	monkeypatch.setattr(screen, "_open_editor", fake_editor)
	select(screen, "Store brand corn")
	screen.edit_button.click()

	assert opened == [stock["store"].id]
	assert screen.status_label.text() == 'Saved changes to "Store brand sweet corn".'
	assert ["Store brand sweet corn", "Beans"] in [row[:2] for row in rows(screen)]
	assert screen.selected_item().name == "Store brand sweet corn"
	assert changes == [True]


def test_cancelled_edit_does_nothing(screen, monkeypatch):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	monkeypatch.setattr(screen, "_open_editor", lambda product_id: False)
	select(screen, "Corn 15oz")
	screen.edit_item()
	assert screen.status_label.text() == ""
	assert changes == []


def test_show_history_asks_for_the_selected_item(screen, stock):
	requests = []
	screen.history_requested.connect(lambda product_id, name: requests.append((product_id, name)))
	select(screen, "Corn 15oz")
	screen.history_button.click()
	assert requests == [(stock["can"].id, "Corn 15oz")]


# --- items without barcodes, scan sheet, labels (guide 08)


@pytest.fixture
def previews(screen, monkeypatch):
	shown = []
	monkeypatch.setattr(screen, "_preview", shown.append)
	return shown


def test_without_barcode_buttons(screen):
	assert screen.new_custom_button.isEnabled()
	assert screen.scan_sheet_button.isEnabled()
	assert not screen.labels_button.isEnabled()
	select(screen, "Corn 15oz")
	assert screen.labels_button.isEnabled()
	select(screen, CORRECTIONS_TEXT)
	assert not screen.labels_button.isEnabled()


def test_new_custom_item(screen, db_conn, monkeypatch):
	codes = []

	def register(code):
		codes.append(code)
		return inv.register_product(db_conn, code, "Apples (1 bag)", "Produce")

	monkeypatch.setattr(screen, "_register_custom", register)
	screen.new_custom_button.click()

	assert codes == ["FB00001"]
	assert "FB00001" in screen.status_label.text()
	assert "scan sheet" in screen.status_label.text()
	assert screen.selected_item().name == "Apples (1 bag)"


def test_cancelled_custom_item_does_nothing(screen, monkeypatch):
	monkeypatch.setattr(screen, "_register_custom", lambda code: None)
	screen.new_custom_item()
	assert screen.status_label.text() == ""


def test_scan_sheet_without_custom_items(screen, previews):
	screen.scan_sheet_button.click()
	assert previews == []
	assert "no items without barcodes" in screen.status_label.text()


def test_scan_sheet_lists_custom_items(screen, db_conn, previews):
	inv.register_product(db_conn, "FB00001", "Bananas (1 bunch)", "Produce")
	inv.register_product(db_conn, "FB00002", "Apples (1 bag)", "Produce")
	screen.print_scan_sheet()
	document = previews[0]
	assert [(e.name, e.category, e.code) for e in document.entries] == [
		("Apples (1 bag)", "Produce", "FB00002"),
		("Bananas (1 bunch)", "Produce", "FB00001"),
	]
	assert document.page_count == 1


def test_print_labels_for_the_selected_item(screen, stock, previews, monkeypatch):
	asked = []
	monkeypatch.setattr(screen, "_ask_label_options", lambda name: asked.append(name) or (5, 6))
	select(screen, "Corn 15oz")
	screen.labels_button.click()
	assert asked == ["Corn 15oz"]
	document = previews[0]
	assert (document.name, document.code, document.count, document.start) == ("Corn 15oz", "0036000291452", 5, 6)


def test_cancelled_label_options_print_nothing(screen, previews, monkeypatch):
	monkeypatch.setattr(screen, "_ask_label_options", lambda name: None)
	select(screen, "Corn 15oz")
	screen.print_labels()
	assert previews == []
