"""The customer menu and the stock report as printable documents, plus the menu options dialog."""

from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout, QWidget

from foodbank import reports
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


@dataclass(frozen=True)
class StockReportDocument:
	tables: list[Table]
	as_of: str  # "YYYY-MM-DD HH:MM"
	title: str = "Stock report"

	@property
	def pages(self) -> list[list[TableChunk]]:
		return reports.paginate(self.tables, REPORT_SLOTS)

	@property
	def page_count(self) -> int:
		return max(1, len(self.pages))

	def paint_page(self, page: PagePainter, number: int) -> None:
		page.text(MARGIN, 12, CONTENT_WIDTH, 11, "Stock report", 22, bold=True)
		page.text(MARGIN, 23, CONTENT_WIDTH, 7, f"As of {self.as_of}", 11, color=GRAY)
		page.text(
			MARGIN, PAGE_HEIGHT - 12, CONTENT_WIDTH, 6,
			f"Page {number + 1} of {self.page_count}", 9, color=GRAY, align=RIGHT,
		)

		pages = self.pages
		y = REPORT_TOP
		for chunk in pages[number] if pages else []:
			table = chunk.table
			title = f"{table.title} (continued)" if chunk.continued else table.title
			page.text(MARGIN, y, CONTENT_WIDTH, REPORT_ROW_HEIGHT, title, 13, bold=True)
			y += REPORT_ROW_HEIGHT
			self._row(page, y, table, table.columns, bold=True)
			page.line(MARGIN, y + REPORT_ROW_HEIGHT, PAGE_WIDTH - MARGIN, y + REPORT_ROW_HEIGHT, color=RULE)
			y += REPORT_ROW_HEIGHT
			for row in chunk.rows:
				if row.highlight:
					page.fill(MARGIN, y, CONTENT_WIDTH, REPORT_ROW_HEIGHT, HIGHLIGHT)
				self._row(page, y, table, row.cells, color=GRAY if row.muted else BLACK)
				y += REPORT_ROW_HEIGHT
			y += REPORT_ROW_HEIGHT  # the gap after a table (paginate() counts it too)

	@staticmethod
	def _row(page: PagePainter, y: float, table: Table, cells: tuple[str, ...], bold: bool = False, color: str = BLACK) -> None:
		x = MARGIN
		for index, (cell, share) in enumerate(zip(cells, table.widths)):
			width = share * CONTENT_WIDTH
			align = RIGHT if index in table.right_aligned else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
			page.text(x + 1.5, y, width - 3, REPORT_ROW_HEIGHT, cell, 10, bold=bold, color=color, align=align)
			x += width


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
