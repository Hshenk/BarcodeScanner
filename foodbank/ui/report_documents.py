"""The customer menu and the stock report as printable documents, plus the menu options dialog."""
import calendar

from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout, QWidget, QComboBox, QSpinBox

from foodbank import reports, stats
from foodbank.labels import INCH
from foodbank.reports import MenuLine, Table, TableChunk
from foodbank.ui.common import set_font
from foodbank.ui.printing import PagePainter

PAGE_WIDTH = 8.5 * INCH
PAGE_HEIGHT = 11 * INCH
MARGIN = 15.0
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
BLACK = "#000000"
GRAY = "#555555"
HIGHLIGHT = "#fff1e0"
RULE = "#999999"
CENTERED = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

MENU_COLUMNS = 2
MENU_TOP = 48.0
MENU_LINE_HEIGHT = 8.5
MENU_BOTTOM = PAGE_HEIGHT - 20
MENU_LINES_PER_COLUMN = int((MENU_BOTTOM - MENU_TOP) // MENU_LINE_HEIGHT)

REPORT_TOP = 36.0
REPORT_ROW_HEIGHT = 6.5
REPORT_BOTTOM = PAGE_HEIGHT - 16
REPORT_SLOTS = int((REPORT_BOTTOM - REPORT_TOP) // REPORT_ROW_HEIGHT)
FIRST_YEAR = 2025  # earliest year offered in the report dialog


def long_date(day: date) -> str:
	"""Saturday, November 21, 2026"""
	return f"{day:%A}, {day:%B} {day.day}, {day.year}"


@dataclass(frozen=True)
class MenuDocument:
	lines: list[MenuLine]
	day: date
	title: str = "Available today"

	@property
	def pages(self) -> list[list[list[MenuLine]]]:
		return reports.layout_columns(self.lines, MENU_LINES_PER_COLUMN, MENU_COLUMNS)

	@property
	def page_count(self) -> int:
		return max(1, len(self.pages))  # an empty menu still prints one page that says so

	def paint_page(self, page: PagePainter, number: int) -> None:
		page.text(MARGIN, 14, CONTENT_WIDTH, 14, "Available today", 30, bold=True, align=CENTERED)
		page.text(MARGIN, 29, CONTENT_WIDTH, 8, long_date(self.day), 14, color=GRAY, align=CENTERED)
		page.line(MARGIN, 41, PAGE_WIDTH - MARGIN, 41, color=RULE)
		footer = ""
		if self.page_count > 1:
			footer += f"   Page {number + 1} of {self.page_count}"
		page.text(MARGIN, PAGE_HEIGHT - 16, CONTENT_WIDTH, 7, footer, 11, color=GRAY, align=CENTERED)

		pages = self.pages
		if not pages:
			page.text(MARGIN, MENU_TOP, CONTENT_WIDTH, 10, "Nothing is in stock right now.", 16, align=CENTERED)
			return
		column_width = CONTENT_WIDTH / MENU_COLUMNS
		for column_number, column in enumerate(pages[number]):
			x = MARGIN + column_number * column_width
			for row, line in enumerate(column):
				y = MENU_TOP + row * MENU_LINE_HEIGHT
				if line.is_heading:
					page.text(x, y, column_width - 4, MENU_LINE_HEIGHT, line.text.upper(), 12, bold=True, color=GRAY)
				else:
					text = f"{line.text}  (limited)" if line.limited else line.text
					page.text(x + 3, y, column_width - 7, MENU_LINE_HEIGHT, f"•  {text}", 15)


def paint_tables(page: PagePainter, chunks: list[TableChunk]) -> None:
	"""Draw the table chunks that paginate() put on this page, from REPORT_TOP down."""
	y = REPORT_TOP
	for chunk in chunks:
		table = chunk.table
		title = f"{table.title} (continued)" if chunk.continued else table.title
		page.text(MARGIN, y, CONTENT_WIDTH, REPORT_ROW_HEIGHT, title, 13, bold=True)
		y += REPORT_ROW_HEIGHT
		_paint_row(page, y, table, table.columns, bold=True)
		page.line(MARGIN, y + REPORT_ROW_HEIGHT, PAGE_WIDTH - MARGIN, y + REPORT_ROW_HEIGHT, color=RULE)
		y += REPORT_ROW_HEIGHT
		for row in chunk.rows:
			if row.highlight:
				page.fill(MARGIN, y, CONTENT_WIDTH, REPORT_ROW_HEIGHT, HIGHLIGHT)
			_paint_row(page, y, table, row.cells, color=GRAY if row.muted else BLACK)
			y += REPORT_ROW_HEIGHT
		y += REPORT_ROW_HEIGHT  # the gap after a table (paginate() counts it too)


def _paint_row(page: PagePainter, y: float, table: Table, cells: tuple[str, ...], bold: bool = False, color: str = BLACK) -> None:
	x = MARGIN
	for index, (cell, share) in enumerate(zip(cells, table.widths)):
		width = share * CONTENT_WIDTH
		align = RIGHT if index in table.right_aligned else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
		page.text(x + 1.5, y, width - 3, REPORT_ROW_HEIGHT, cell, 10, bold=bold, color=color, align=align)
		x += width


@dataclass(frozen=True)
class TablesDocument:
	"""A report made of tables, with a heading and a line under it, paginated automatically."""

	heading: str
	subheading: str
	tables: list[Table]

	@property
	def title(self) -> str:
		return self.heading

	@property
	def pages(self) -> list[list[TableChunk]]:
		return reports.paginate(self.tables, REPORT_SLOTS)

	@property
	def page_count(self) -> int:
		return max(1, len(self.pages))

	def paint_page(self, page: PagePainter, number: int) -> None:
		page.text(MARGIN, 12, CONTENT_WIDTH, 11, self.heading, 22, bold=True)
		page.text(MARGIN, 23, CONTENT_WIDTH, 7, self.subheading, 11, color=GRAY)
		page.text(
			MARGIN, PAGE_HEIGHT - 12, CONTENT_WIDTH, 6,
			f"Page {number + 1} of {self.page_count}", 9, color=GRAY, align=RIGHT,
		)
		pages = self.pages
		paint_tables(page, pages[number] if pages else [])


def StockReportDocument(tables: list[Table], as_of: str) -> TablesDocument:
	"""The current stock report (guide 09a), now built on TablesDocument."""
	return TablesDocument("Stock report", f"As of {as_of}", tables)

def PeriodReportDocument(report: stats.PeriodReport) -> TablesDocument:
	"""A monthly or yearly report."""
	return TablesDocument(report.heading, report.subheading, reports.period_report_tables(report))


class MenuOptionsDialog(QDialog):
	"""Categories or items, and whether to mark low stock as "limited"."""

	def __init__(self, by_items: bool, show_limited: bool, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setWindowTitle("Print the customer menu")
		set_font(self, 14)

		intro = QLabel("A list of what's in stock today, without counts, to show or hand to clients.")
		intro.setWordWrap(True)
		self.categories_radio = QRadioButton('List categories (for example "Canned corn")')
		self.items_radio = QRadioButton("List individual items, grouped by category")
		(self.items_radio if by_items else self.categories_radio).setChecked(True)
		self.limited_check = QCheckBox('Mark things that are running low as "(limited)"')
		self.limited_check.setChecked(show_limited)

		self.cancel_button = QPushButton("Cancel")
		self.preview_button = QPushButton("Preview…")
		for button in (self.cancel_button, self.preview_button):
			button.setMinimumHeight(44)
			button.setAutoDefault(False)
		self.cancel_button.clicked.connect(self.reject)
		self.preview_button.clicked.connect(self.accept)
		buttons = QHBoxLayout()
		buttons.addStretch()
		buttons.addWidget(self.cancel_button)
		buttons.addWidget(self.preview_button)

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addSpacing(6)
		layout.addWidget(self.categories_radio)
		layout.addWidget(self.items_radio)
		layout.addSpacing(6)
		layout.addWidget(self.limited_check)
		layout.addSpacing(6)
		layout.addLayout(buttons)

	def options(self) -> tuple[bool, bool]:
		"""(list items instead of categories, mark low stock as limited)"""
		return self.items_radio.isChecked(), self.limited_check.isChecked()

@dataclass(frozen=True)
class ReportChoice:
	kind: str  # "stock", "month" or "year"
	year: int
	month: int


class ReportChoiceDialog(QDialog):
	"""Current stock, one month, or one year."""

	def __init__(self, today: date, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setWindowTitle("Print a report")
		set_font(self, 14)

		self.stock_radio = QRadioButton("Current stock, with counts and predictions")
		self.month_radio = QRadioButton("One month:")
		self.year_radio = QRadioButton("One year:")
		self.stock_radio.setChecked(True)

		previous = date(today.year - 1, 12, 1) if today.month == 1 else date(today.year, today.month - 1, 1)
		self.month_box = QComboBox()
		self.month_box.addItems([calendar.month_name[m] for m in range(1, 13)])
		self.month_box.setCurrentIndex(previous.month - 1)
		self.month_year_box = QSpinBox()
		self.month_year_box.setRange(FIRST_YEAR, today.year)
		self.month_year_box.setValue(previous.year)
		self.year_box = QSpinBox()
		self.year_box.setRange(FIRST_YEAR, today.year)
		self.year_box.setValue(today.year)

		month_row = QHBoxLayout()
		month_row.addWidget(self.month_radio)
		month_row.addWidget(self.month_box)
		month_row.addWidget(self.month_year_box)
		month_row.addStretch()
		year_row = QHBoxLayout()
		year_row.addWidget(self.year_radio)
		year_row.addWidget(self.year_box)
		year_row.addStretch()
		for radio in (self.stock_radio, self.month_radio, self.year_radio):
			radio.toggled.connect(self._update_enabled)

		self.cancel_button = QPushButton("Cancel")
		self.preview_button = QPushButton("Preview…")
		for button in (self.cancel_button, self.preview_button):
			button.setMinimumHeight(44)
			button.setAutoDefault(False)
		self.cancel_button.clicked.connect(self.reject)
		self.preview_button.clicked.connect(self.accept)
		buttons = QHBoxLayout()
		buttons.addStretch()
		buttons.addWidget(self.cancel_button)
		buttons.addWidget(self.preview_button)

		layout = QVBoxLayout(self)
		layout.addWidget(self.stock_radio)
		layout.addLayout(month_row)
		layout.addLayout(year_row)
		layout.addSpacing(8)
		layout.addLayout(buttons)
		self._update_enabled()

	def _update_enabled(self) -> None:
		self.month_box.setEnabled(self.month_radio.isChecked())
		self.month_year_box.setEnabled(self.month_radio.isChecked())
		self.year_box.setEnabled(self.year_radio.isChecked())

	def choice(self) -> ReportChoice:
		if self.month_radio.isChecked():
			return ReportChoice("month", self.month_year_box.value(), self.month_box.currentIndex() + 1)
		if self.year_radio.isChecked():
			return ReportChoice("year", self.year_box.value(), 1)
		return ReportChoice("stock", 0, 0)
