"""Printing: drawing pages in millimetres, the scan sheet and label documents, print preview, PDF."""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPageLayout, QPageSize, QPagedPaintDevice, QPainter, QPdfWriter, QPen
from PySide6.QtPrintSupport import QPrinter, QPrintPreviewDialog
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from foodbank import labels
from foodbank.labels import AVERY_5160, SCAN_SHEET
from foodbank.ui.common import set_font

FONT_FAMILY = "Segoe UI"
BLACK = "#000000"
GRAY = "#555555"
LIGHT_GRAY = "#bbbbbb"
PDF_RESOLUTION = 1200
MAX_LABELS = 300


class PagePainter:
	"""Draws on one page using millimetres, measured from the paper's top-left corner."""

	def __init__(self, painter: QPainter, dpi: float) -> None:
		self.painter = painter
		self.dpi = dpi

	def px(self, millimetres: float) -> float:
		"""Millimetres to device dots."""
		return millimetres * self.dpi / labels.INCH

	def text(
		self,
		x: float,
		y: float,
		width: float,
		height: float,
		text: str,
		point_size: float,
		bold: bool = False,
		color: str = BLACK,
		align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
	) -> None:
		"""Draw one line of text in a box, shortened with "…" if it doesn't fit."""
		font = QFont(FONT_FAMILY)
		font.setPointSizeF(point_size)
		font.setBold(bold)
		self.painter.setFont(font)
		self.painter.setPen(QColor(color))
		rect = QRectF(self.px(x), self.px(y), self.px(width), self.px(height))
		metrics = QFontMetricsF(font, self.painter.device())
		shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
		self.painter.drawText(rect, align, shown)

	def box(self, x: float, y: float, width: float, height: float, color: str = LIGHT_GRAY) -> None:
		self.painter.setPen(QPen(QColor(color), self.px(0.3)))
		self.painter.setBrush(Qt.BrushStyle.NoBrush)
		radius = self.px(2)
		self.painter.drawRoundedRect(QRectF(self.px(x), self.px(y), self.px(width), self.px(height)), radius, radius)
	
	def line(self, x1: float, y1: float, x2: float, y2: float, color: str = LIGHT_GRAY, width: float = 0.3) -> None:
		self.painter.setPen(QPen(QColor(color), self.px(width)))
		self.painter.drawLine(QPointF(self.px(x1), self.px(y1)), QPointF(self.px(x2), self.px(y2)))

	def fill(self, x: float, y: float, width: float, height: float, color: str) -> None:
		"""A solid rectangle, e.g. to shade a table row."""
		self.painter.fillRect(QRectF(self.px(x), self.px(y), self.px(width), self.px(height)), QColor(color))

	def barcode(self, x: float, y: float, height: float, text: str, max_width: float) -> None:
		"""Draw text as a Code 128 barcode, quiet zones included, within max_width (mm) from x."""
		widths = labels.code128_widths(text)
		# A whole number of device dots per module, so every bar comes out exactly as wide as it should.
		module = max(1, math.floor(self.px(labels.module_width_for(text, max_width))))
		left = math.floor(self.px(x)) + labels.QUIET_ZONE_MODULES * module
		top = self.px(y)
		bar_height = self.px(height)
		self.painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
		self.painter.setPen(Qt.PenStyle.NoPen)
		for position, width in enumerate(widths):
			if position % 2 == 0:  # even positions are bars, odd ones are spaces
				self.painter.fillRect(QRectF(left, top, width * module, bar_height), QColor(BLACK))
			left += width * module
		self.painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)


class Document(Protocol):
	"""Anything that can be printed: a title, a number of pages, and a way to draw each one."""

	title: str

	@property
	def page_count(self) -> int: ...

	def paint_page(self, page: PagePainter, number: int) -> None: ...


@dataclass(frozen=True)
class ScanSheetEntry:
	name: str
	category: str
	code: str


@dataclass(frozen=True)
class ScanSheetDocument:
	entries: list[ScanSheetEntry]
	printed_on: str  # "YYYY-MM-DD"
	title: str = "Scan sheet"

	@property
	def page_count(self) -> int:
		return labels.page_count(len(self.entries), SCAN_SHEET)

	def paint_page(self, page: PagePainter, number: int) -> None:
		layout = SCAN_SHEET
		margin = layout.left
		usable = layout.page_width - 2 * margin
		page.text(margin, 12, usable, 10, "Scan sheet: items without barcodes", 18, bold=True)
		page.text(
			margin, 21, usable, 6,
			f"Scan the barcode next to the item. Printed {self.printed_on}.",
			10, color=GRAY,
		)
		page.text(
			margin, layout.page_height - 9, usable, 6,
			f"Page {number + 1} of {self.page_count}", 9, color=GRAY, align=Qt.AlignmentFlag.AlignRight,
		)

		first = number * layout.per_page
		for index, entry in enumerate(self.entries[first:first + layout.per_page]):
			x, y = layout.cell(index)
			pad = 3
			inner = layout.cell_width - 2 * pad
			page.box(x, y, layout.cell_width, layout.cell_height)
			page.text(x + pad, y + 2, inner, 8, entry.name, 15, bold=True)
			page.text(x + pad, y + 9.5, inner, 4.5, entry.category, 9, color=GRAY)
			page.barcode(x + pad, y + 14.5, 11, entry.code, max_width=inner * 0.75)
			page.text(x + pad, y + 26, inner, 4.5, entry.code, 9)


@dataclass(frozen=True)
class LabelDocument:
	name: str
	code: str
	count: int
	start: int = 0  # how many labels to skip at the top of the first sheet

	@property
	def title(self) -> str:
		return f"Labels: {self.name}"

	@property
	def page_count(self) -> int:
		return labels.page_count(self.count, AVERY_5160, self.start)

	def paint_page(self, page: PagePainter, number: int) -> None:
		pad = 2.5
		inner = AVERY_5160.cell_width - 2 * pad
		for label_page, x, y in labels.place(self.count, AVERY_5160, self.start):
			if label_page != number:
				continue
			page.text(x + pad, y + 2, inner, 5, self.name, 9, bold=True)
			page.barcode(x + pad, y + 7.5, 11, self.code, max_width=inner)
			page.text(x + pad, y + 19, inner, 4, self.code, 7)


# --- Output --------------------------------------------------------------------------


def render(device: QPagedPaintDevice, document: Document) -> None:
	"""Draw every page of the document onto a printer or PDF writer."""
	painter = QPainter(device)
	try:
		for number in range(document.page_count):
			if number > 0:
				device.newPage()
			document.paint_page(PagePainter(painter, device.logicalDpiX()), number)
	finally:
		painter.end()


def print_with_preview(parent: QWidget, document: Document) -> None:
	"""Show a print preview; the person prints from there (or saves a PDF by choosing "Microsoft Print to PDF")."""
	printer = QPrinter(QPrinter.PrinterMode.HighResolution)
	printer.setPageSize(QPageSize(QPageSize.PageSizeId.Letter))
	printer.setPageOrientation(QPageLayout.Orientation.Portrait)
	printer.setFullPage(True)  # measure from the paper's corner, not from the printer's margins
	printer.setDocName(document.title)
	dialog = QPrintPreviewDialog(printer, parent)
	dialog.setWindowTitle(f"Print preview: {document.title}")
	dialog.resize(1000, 800)
	dialog.paintRequested.connect(lambda device: render(device, document))
	dialog.exec()


def pdf_bytes(document: Document) -> bytes:
	"""The document as the contents of a PDF file, built in memory."""
	buffer = QBuffer()
	buffer.open(QIODevice.OpenModeFlag.WriteOnly)
	writer = QPdfWriter(buffer)
	writer.setPageSize(QPageSize(QPageSize.PageSizeId.Letter))
	writer.setPageMargins(QMarginsF(0, 0, 0, 0))
	writer.setResolution(PDF_RESOLUTION)
	writer.setTitle(document.title)
	render(writer, document)
	return buffer.data().data()


def save_pdf(path: Path, document: Document) -> None:
	"""Save the document as a PDF file. Raises OSError if the file can't be written."""
	path.write_bytes(pdf_bytes(document))



# --- Label options --------------------------------------------------------------------


class LabelOptionsDialog(QDialog):
	"""How many labels to print, and which label on the sheet to start at."""

	def __init__(self, item_name: str, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setWindowTitle("Print labels")
		set_font(self, 14)

		intro = QLabel(f"Labels for <b>{item_name}</b> on {AVERY_5160.name} sheets.")
		intro.setWordWrap(True)
		self.count_box = QSpinBox()
		self.count_box.setRange(1, MAX_LABELS)
		self.count_box.setValue(AVERY_5160.per_page)
		self.start_box = QSpinBox()
		self.start_box.setRange(1, AVERY_5160.per_page)
		hint = QLabel(
			"Labels are numbered across, then down (the top row is 1, 2, 3). "
			"Start later to use up a partly used sheet."
		)
		hint.setWordWrap(True)
		hint.setStyleSheet(f"color: {GRAY};")
		self.sheets_label = QLabel()
		self.count_box.valueChanged.connect(self._update_sheets)
		self.start_box.valueChanged.connect(self._update_sheets)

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

		form = QFormLayout()
		form.addRow("How many labels:", self.count_box)
		form.addRow("Start at label #:", self.start_box)

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addLayout(form)
		layout.addWidget(hint)
		layout.addWidget(self.sheets_label)
		layout.addLayout(buttons)
		self._update_sheets()

	def options(self) -> tuple[int, int]:
		"""(how many labels, how many to skip at the top of the first sheet)."""
		return self.count_box.value(), self.start_box.value() - 1

	def _update_sheets(self) -> None:
		count, start = self.options()
		sheets = labels.page_count(count, AVERY_5160, start)
		self.sheets_label.setText("Uses 1 sheet." if sheets == 1 else f"Uses {sheets} sheets.")
