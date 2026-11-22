import csv

import pytest

from foodbank import inventory as inv
from foodbank import reports
from foodbank.reports import MenuLine, ReportRow, Table

CAN_BARCODE = "036000291452"
CASE_BARCODE = "10036000291459"
BEANS_BARCODE = "4006381333931"


@pytest.fixture
def stock(db_conn):
	"""Canned corn (low: 20 + whole-category correction -2 = 18, warns at 30), Beans (-2),
	Pasta (0 in stock), Cereal (44, warns at 20), Jalapeños (5).
	"""
	corn = inv.create_category(db_conn, "Canned corn", low_stock_threshold=30)
	beans = inv.create_category(db_conn, "Beans", low_stock_threshold=10)
	pasta = inv.create_category(db_conn, "Pasta")
	cereal = inv.create_category(db_conn, "Cereal", low_stock_threshold=20)
	peppers = inv.create_category(db_conn, "Jalapeños")
	can = inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)
	case = inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	store = inv.create_product(db_conn, "00012345678905", "Store brand corn", corn.id)
	black = inv.create_product(db_conn, BEANS_BARCODE, "Black beans", beans.id)
	flakes = inv.register_product(db_conn, "FB00001", "Corn flakes", "Cereal")
	pepper = inv.register_product(db_conn, "FB00002", "=Hot peppers", "Jalapeños")
	inv.add_stock(db_conn, case.id)  # can item +24
	inv.remove_stock(db_conn, can.id, count=4)  # 20
	inv.adjust_to_count(db_conn, corn.id, 18)  # whole-category correction -2
	inv.remove_stock(db_conn, black.id, count=2)
	inv.add_stock(db_conn, flakes.id, count=44)
	inv.add_stock(db_conn, pepper.id, count=5)
	return {"corn": corn, "beans": beans, "pasta": pasta, "can": can, "store": store}


# --- status helpers


def test_status_text_and_attention(stock, db_conn):
	levels = {level.name: level for level in inv.list_stock_levels(db_conn)}
	assert reports.status_text(levels["Canned corn"]) == "Running low"
	assert reports.status_text(levels["Beans"]) == "Below zero: count it"
	assert reports.status_text(levels["Cereal"]) == "OK"
	assert reports.needs_attention(levels["Canned corn"]) and reports.needs_attention(levels["Beans"])
	assert not reports.needs_attention(levels["Pasta"])


# --- customer menu


def test_menu_by_category_lists_only_what_is_in_stock(db_conn, stock):
	assert reports.menu_lines(db_conn) == [
		MenuLine("Canned corn", limited=True),
		MenuLine("Cereal"),
		MenuLine("Jalapeños"),
	]


def test_menu_without_limited_marks(db_conn, stock):
	assert not any(line.limited for line in reports.menu_lines(db_conn, show_limited=False))


def test_menu_by_item_groups_items_in_stock_under_headings(db_conn, stock):
	assert reports.menu_lines(db_conn, by_items=True) == [
		MenuLine("Canned corn", is_heading=True),
		MenuLine("Corn 15oz", limited=True),  # Store brand corn has 0, so it's left out
		MenuLine("Cereal", is_heading=True),
		MenuLine("Corn flakes"),
		MenuLine("Jalapeños", is_heading=True),
		MenuLine("=Hot peppers"),
	]


def test_menu_never_contains_counts(db_conn, stock):
	for by_items in (False, True):
		for line in reports.menu_lines(db_conn, by_items=by_items):
			assert not any(character.isdigit() for character in line.text.replace("15oz", ""))


def test_menu_options_are_remembered(db_conn):
	assert reports.get_menu_options(db_conn) == (False, True)  # defaults
	reports.save_menu_options(db_conn, by_items=True, show_limited=False)
	assert reports.get_menu_options(db_conn) == (True, False)
	reports.save_menu_options(db_conn, by_items=False, show_limited=True)
	assert reports.get_menu_options(db_conn) == (False, True)


def entry(name):
	return MenuLine(name)


def heading(name):
	return MenuLine(name, is_heading=True)


def test_layout_columns_fills_down_then_across_then_pages():
	lines = [entry(str(n)) for n in range(1, 12)]
	pages = reports.layout_columns(lines, per_column=3, columns=2)
	assert [[[line.text for line in column] for column in page] for page in pages] == [
		[["1", "2", "3"], ["4", "5", "6"]],
		[["7", "8", "9"], ["10", "11"]],
	]


def test_layout_columns_never_leaves_a_heading_at_the_bottom():
	lines = [heading("A"), entry("a1"), entry("a2"), heading("B"), entry("b1")]
	pages = reports.layout_columns(lines, per_column=4, columns=2)
	assert [[line.text for line in column] for column in pages[0]] == [["A", "a1", "a2"], ["B", "b1"]]


def test_layout_columns_allows_a_heading_as_the_very_last_line():
	pages = reports.layout_columns([entry("x"), heading("H")], per_column=2, columns=1)
	assert [[line.text for line in column] for column in pages[0]] == [["x", "H"]]


def test_layout_columns_empty_and_bad_sizes():
	assert reports.layout_columns([], per_column=5, columns=2) == []
	with pytest.raises(ValueError):
		reports.layout_columns([entry("x")], per_column=1, columns=2)


# --- stock report


def test_stock_report_categories_table(db_conn, stock):
	categories = reports.stock_report_tables(db_conn)[0]
	assert categories.title == "Categories"
	assert [row.cells for row in categories.rows] == [
		("Beans", "-2", "10", "Below zero: count it"),
		("Canned corn", "18", "30", "Running low"),
		("Cereal", "44", "20", "OK"),
		("Jalapeños", "5", "—", "OK"),
		("Pasta", "0", "—", "OK"),
	]
	assert [row.highlight for row in categories.rows] == [True, True, False, False, False]
	assert sum(categories.widths) == pytest.approx(1)


def test_stock_report_items_table_includes_corrections(db_conn, stock):
	items = reports.stock_report_tables(db_conn)[1]
	assert [(row.cells, row.muted) for row in items.rows] == [
		(("Black beans", "Beans", "-2"), False),
		(("Corn 15oz", "Canned corn", "20"), False),
		(("Store brand corn", "Canned corn", "0"), False),
		((reports.CORRECTIONS_LABEL, "Canned corn", "-2"), True),
		(("Corn flakes", "Cereal", "44"), False),
		(("=Hot peppers", "Jalapeños", "5"), False),
	]
	assert sum(items.widths) == pytest.approx(1)


def test_empty_database_report_says_none_yet(db_conn):
	for table in reports.stock_report_tables(db_conn):
		assert [row.cells for row in table.rows] == [("None yet",)]


def table(title, rows):
	return Table(title, ("Name",), (1.0,), (), tuple(ReportRow((f"{title}{n}",)) for n in range(rows)))


def chunks(pages):
	return [[(c.table.title, len(c.rows), c.continued) for c in page] for page in pages]


def test_paginate_fits_small_tables_on_one_page():
	pages = reports.paginate([table("A", 3), table("B", 2)], slots_per_page=20)
	assert chunks(pages) == [[("A", 3, False), ("B", 2, False)]]  # 2+3 +1 gap + 2+2 = 10 slots


def test_paginate_splits_a_long_table_and_marks_continuations():
	pages = reports.paginate([table("A", 25)], slots_per_page=10)
	assert chunks(pages) == [[("A", 8, False)], [("A", 8, True)], [("A", 8, True)], [("A", 1, True)]]


def test_paginate_never_leaves_a_heading_without_rows():
	# After A (2 + 6 rows + 1 gap = 9 slots), only 1 slot is left: B must start on the next page.
	pages = reports.paginate([table("A", 6), table("B", 3)], slots_per_page=10)
	assert chunks(pages) == [[("A", 6, False)], [("B", 3, False)]]


def test_paginate_keeps_every_row_once_in_order():
	tables = [table("A", 17), table("B", 40), table("C", 1)]
	pages = reports.paginate(tables, slots_per_page=12)
	seen = [row.cells[0] for page in pages for chunk in page for row in chunk.rows]
	assert seen == [row.cells[0] for t in tables for row in t.rows]
	for page in pages:
		used = sum(2 + len(chunk.rows) for chunk in page) + len(page) - 1
		assert used <= 12


def test_paginate_rejects_pages_too_small_for_a_row():
	with pytest.raises(ValueError):
		reports.paginate([table("A", 1)], slots_per_page=2)


# --- Excel export


def read_csv(path):
	with open(path, newline="", encoding="utf-8-sig") as file:
		return list(csv.reader(file))


def test_export_stock_csv(db_conn, stock, tmp_path):
	path = tmp_path / "stock.csv"
	count = reports.export_stock_csv(db_conn, path)
	rows = read_csv(path)
	assert rows[0] == reports.EXPORT_COLUMNS
	assert rows[1:] == [
		["Beans", "Black beans", "-2", "-2", "10", "Below zero: count it"],
		["Canned corn", "Corn 15oz", "20", "18", "30", "Running low"],
		["Canned corn", "Store brand corn", "0", "18", "30", "Running low"],
		["Canned corn", reports.CORRECTIONS_LABEL, "-2", "18", "30", "Running low"],
		["Cereal", "Corn flakes", "44", "44", "20", "OK"],
		["Jalapeños", "'=Hot peppers", "5", "5", "", "OK"],  # formula-like text is protected
		["Pasta", "", "", "0", "", "OK"],  # a category with no items still gets a row
	]
	assert count == 7


def test_export_item_stock_adds_up_to_category_stock(db_conn, stock, tmp_path):
	path = tmp_path / "stock.csv"
	reports.export_stock_csv(db_conn, path)
	corn_rows = [row for row in read_csv(path)[1:] if row[0] == "Canned corn"]
	assert sum(int(row[2]) for row in corn_rows) == int(corn_rows[0][3])


def test_export_starts_with_a_byte_order_mark_for_excel(db_conn, stock, tmp_path):
	path = tmp_path / "stock.csv"
	reports.export_stock_csv(db_conn, path)
	raw = path.read_bytes()
	assert raw.startswith(b"\xef\xbb\xbf")
	assert "Jalapeños".encode("utf-8") in raw
	assert b"\r\r\n" not in raw  # newline="" avoids blank lines between rows on Windows


@pytest.mark.parametrize(
	"text, expected",
	[("=SUM(A1)", "'=SUM(A1)"), ("+1", "'+1"), ("-Spicy-", "'-Spicy-"), ("@home", "'@home"), ("Corn", "Corn"), ("", "")],
)
def test_text_cells_are_protected_from_formulas(text, expected):
	assert reports._text(text) == expected
