import re
from datetime import date

import pytest

from foodbank.reports import MenuLine, ReportRow, Table
from foodbank.ui import report_documents as rd
from foodbank.ui.printing import save_pdf
from foodbank.ui.report_documents import MenuDocument, MenuOptionsDialog, StockReportDocument, long_date


class RecordingPage:
	"""Stands in for PagePainter and records what would be drawn."""

	def __init__(self):
		self.texts = []  # (x, y, text, bold, color)
		self.fills = []
		self.lines = []

	def text(self, x, y, width, height, text, point_size, bold=False, color=None, align=None):
		self.texts.append((round(x, 2), round(y, 2), text, bold, color))

	def line(self, x1, y1, x2, y2, color=None, width=0.3):
		self.lines.append((y1, y2))

	def fill(self, x, y, width, height, color):
		self.fills.append((round(y, 2), color))

	def strings(self):
		return [text for x, y, text, bold, color in self.texts]


def pdf_pages(path):
	return len(re.findall(rb"/Type\s*/Page(?!s)", path.read_bytes()))


def test_long_date():
	assert long_date(date(2026, 11, 21)) == "Saturday, November 21, 2026"
	assert long_date(date(2026, 3, 1)) == "Sunday, March 1, 2026"  # no leading zero


# --- customer menu


def test_menu_page_shows_title_date_entries_and_limited(qapp):
	lines = [MenuLine("Produce", is_heading=True), MenuLine("Apples"), MenuLine("Bananas", limited=True)]
	page = RecordingPage()
	MenuDocument(lines, date(2026, 11, 21)).paint_page(page, 0)
	strings = page.strings()
	assert "Available today" in strings
	assert "Saturday, November 21, 2026" in strings
	assert "PRODUCE" in strings
	assert "•  Apples" in strings
	assert "•  Bananas  (limited)" in strings
	assert not any("Page" in text for text in strings)  # a one-page menu has no page numbers


def test_menu_fills_columns_and_pages(qapp):
	lines = [MenuLine(f"Item {n}") for n in range(1, rd.MENU_LINES_PER_COLUMN * 2 + 2)]
	document = MenuDocument(lines, date(2026, 11, 21))
	assert document.page_count == 2
	first, second = RecordingPage(), RecordingPage()
	document.paint_page(first, 0)
	document.paint_page(second, 1)
	first_items = [(x, text) for x, y, text, bold, color in first.texts if text.startswith("•")]
	assert len(first_items) == rd.MENU_LINES_PER_COLUMN * 2
	assert len({x for x, text in first_items}) == 2  # two columns
	assert [text for x, y, text, b, c in second.texts if text.startswith("•")] == [f"•  Item {len(lines)}"]
	assert any("Page 2 of 2" in text for text in second.strings())


def test_menu_entries_stay_between_header_and_footer(qapp):
	lines = [MenuLine(f"Item {n}") for n in range(60)]
	page = RecordingPage()
	MenuDocument(lines, date(2026, 11, 21)).paint_page(page, 0)
	ys = [y for x, y, text, bold, color in page.texts if text.startswith("•")]
	assert min(ys) >= rd.MENU_TOP
	assert max(ys) + rd.MENU_LINE_HEIGHT <= rd.MENU_BOTTOM


def test_empty_menu_prints_one_page_saying_so(qapp):
	document = MenuDocument([], date(2026, 11, 21))
	assert document.page_count == 1
	page = RecordingPage()
	document.paint_page(page, 0)
	assert "Nothing is in stock right now." in page.strings()


# --- stock report


def make_table(title, count, highlight_every=0):
	rows = tuple(
		ReportRow((f"{title} {n}", str(n)), highlight=bool(highlight_every) and n % highlight_every == 0)
		for n in range(count)
	)
	return Table(title, ("Name", "In stock"), (0.8, 0.2), (1,), rows)


def test_stock_report_page_contents(qapp):
	tables = [make_table("Categories", 3, highlight_every=2), make_table("Items", 2)]
	page = RecordingPage()
	StockReportDocument(tables, "2026-11-21 14:05").paint_page(page, 0)
	strings = page.strings()
	assert strings[:2] == ["Stock report", "As of 2026-11-21 14:05"]
	assert "Page 1 of 1" in strings
	assert "Categories" in strings and "Items" in strings
	assert strings.count("Name") == 2 and strings.count("In stock") == 2  # column headings for each table
	assert len(page.fills) == 2  # rows 0 and 2 are highlighted
	bold_titles = [text for x, y, text, bold, color in page.texts if bold]
	assert "Categories" in bold_titles


def test_long_report_continues_with_headings_and_stays_on_the_page(qapp):
	document = StockReportDocument([make_table("Items", 100)], "2026-11-21 14:05")
	assert document.page_count > 2
	for number in range(document.page_count):
		page = RecordingPage()
		document.paint_page(page, number)
		rows = [y for x, y, text, bold, color in page.texts if text.startswith("Items ")]
		assert max(rows) + rd.REPORT_ROW_HEIGHT <= rd.REPORT_BOTTOM
		if number > 0:
			assert "Items (continued)" in page.strings()
			assert "Name" in page.strings()


def test_muted_rows_are_gray(qapp):
	table = Table("Items", ("Name",), (1.0,), (), (ReportRow(("Corrections",), muted=True),))
	page = RecordingPage()
	StockReportDocument([table], "now").paint_page(page, 0)
	assert ("Corrections", rd.GRAY) in [(text, color) for x, y, text, bold, color in page.texts]


def test_menu_and_report_render_to_pdf(qapp, tmp_path):
	menu = tmp_path / "menu.pdf"
	report = tmp_path / "report.pdf"
	save_pdf(menu, MenuDocument([MenuLine(f"Item {n}") for n in range(70)], date(2026, 11, 21)))
	save_pdf(report, StockReportDocument([make_table("Categories", 20, 3), make_table("Items", 60)], "2026-11-21 14:05"))
	assert pdf_pages(menu) == 2
	assert pdf_pages(report) == StockReportDocument([make_table("Categories", 20, 3), make_table("Items", 60)], "x").page_count


# --- menu options dialog


@pytest.mark.parametrize("by_items, show_limited", [(False, True), (True, False)])
def test_menu_options_dialog_starts_with_the_given_choices(qapp, by_items, show_limited):
	dialog = MenuOptionsDialog(by_items, show_limited)
	assert dialog.options() == (by_items, show_limited)
	assert dialog.items_radio.isChecked() == by_items
	assert dialog.categories_radio.isChecked() != by_items
	dialog.deleteLater()


def test_menu_options_dialog_changes(qapp):
	dialog = MenuOptionsDialog(False, True)
	dialog.items_radio.setChecked(True)
	dialog.limited_check.setChecked(False)
	assert dialog.options() == (True, False)
	assert not dialog.categories_radio.isChecked()  # radio buttons are exclusive
	assert not dialog.preview_button.autoDefault()
	dialog.deleteLater()


# --- table documents, period reports, report choice (guide 11)


def test_stock_report_document_is_a_tables_document(qapp):
	document = StockReportDocument([make_table("Categories", 2)], "2026-12-03 10:00")
	assert isinstance(document, rd.TablesDocument)
	assert document.title == "Stock report"
	page = RecordingPage()
	document.paint_page(page, 0)
	assert page.strings()[:2] == ["Stock report", "As of 2026-12-03 10:00"]


def test_period_report_document(qapp):
	from foodbank.stats import Activity, PeriodReport

	report = PeriodReport("Yearly report: 2026 (so far)", "2026-01-01 to 2026-12-31", Activity(donated=5), [], [], [])
	document = rd.PeriodReportDocument(report)
	assert document.title == "Yearly report: 2026 (so far)"
	page = RecordingPage()
	document.paint_page(page, 0)
	strings = page.strings()
	assert strings[:2] == ["Yearly report: 2026 (so far)", "2026-01-01 to 2026-12-31"]
	assert "Summary" in strings and "By month" in strings and "Most given out" in strings


@pytest.mark.parametrize(
	"today, month_index, month_year",
	[(date(2026, 12, 3), 10, 2026), (date(2027, 1, 15), 11, 2026)],  # defaults to last month, even across New Year
)
def test_report_choice_dialog_defaults(qapp, today, month_index, month_year):
	dialog = rd.ReportChoiceDialog(today)
	assert dialog.choice() == rd.ReportChoice("stock", 0, 0)
	assert dialog.month_box.currentIndex() == month_index
	assert dialog.month_year_box.value() == month_year
	assert dialog.year_box.value() == today.year
	assert dialog.year_box.maximum() == today.year
	assert not dialog.month_box.isEnabled() and not dialog.year_box.isEnabled()
	dialog.deleteLater()


def test_report_choice_dialog_choices(qapp):
	dialog = rd.ReportChoiceDialog(date(2026, 12, 3))
	dialog.month_radio.setChecked(True)
	assert dialog.month_box.isEnabled() and dialog.month_year_box.isEnabled()
	assert not dialog.year_box.isEnabled()
	dialog.month_box.setCurrentIndex(2)
	assert dialog.choice() == rd.ReportChoice("month", 2026, 3)
	dialog.year_radio.setChecked(True)
	dialog.year_box.setValue(2025)
	assert dialog.choice() == rd.ReportChoice("year", 2025, 1)
	assert not dialog.month_box.isEnabled()
	assert not dialog.preview_button.autoDefault()
	dialog.deleteLater()
