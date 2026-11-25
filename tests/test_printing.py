import re

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from foodbank import labels
from foodbank.labels import AVERY_5160, SCAN_SHEET
from foodbank.ui.printing import (
	LabelDocument,
	LabelOptionsDialog,
	PagePainter,
	ScanSheetDocument,
	ScanSheetEntry,
	save_pdf,
)


def draw_barcode(text, dpi, x=5.0, max_width=100.0):
	"""Draw a barcode on a white image; return the image and the row of pixels through its middle."""
	width_px = int((x + max_width + 10) * dpi / 25.4)
	image = QImage(width_px, int(20 * dpi / 25.4), QImage.Format.Format_RGB32)
	image.fill(QColor("white"))
	painter = QPainter(image)
	PagePainter(painter, dpi).barcode(x, 2, 10, text, max_width)
	painter.end()
	middle = int(7 * dpi / 25.4)
	row = [image.pixelColor(column, middle).lightness() < 128 for column in range(image.width())]
	return image, row


def runs(row):
	"""Lengths of alternating dark/light runs, from the first dark pixel to the last one."""
	first = row.index(True)
	last = len(row) - 1 - row[::-1].index(True)
	lengths, current, length = [], row[first], 0
	for dark in row[first:last + 1]:
		if dark == current:
			length += 1
		else:
			lengths.append(length)
			current, length = dark, 1
	lengths.append(length)
	return first, lengths


# --- drawing barcodes


@pytest.mark.parametrize("dpi", [254, 300, 600])
def test_drawn_barcode_has_exact_bar_widths(qapp, dpi):
	text = "FB00042"
	_, row = draw_barcode(text, dpi)
	first, lengths = runs(row)
	module = int(labels.PREFERRED_MODULE_MM * dpi / 25.4)  # rounded down to whole pixels
	assert all(length % module == 0 for length in lengths)
	assert [length // module for length in lengths] == labels.code128_widths(text)


def test_barcode_has_quiet_zones_inside_the_given_width(qapp):
	dpi = 254  # 10 pixels per millimetre
	_, row = draw_barcode("FB00042", dpi, x=5, max_width=100)
	first, lengths = runs(row)
	module = 3  # 0.33 mm at 10 px/mm, rounded down
	assert first == 50 + labels.QUIET_ZONE_MODULES * module  # starts after a 10-module quiet zone at x = 5 mm
	assert not any(row[:first])
	end = first + sum(lengths)
	assert not any(row[end:end + labels.QUIET_ZONE_MODULES * module])


def test_long_barcode_shrinks_to_fit(qapp):
	dpi = 600
	text = "0036000291452"
	max_width = 40.0
	_, row = draw_barcode(text, dpi, max_width=max_width)
	first, lengths = runs(row)
	module = lengths[0] // labels.code128_widths(text)[0]
	total_px = (sum(labels.code128_widths(text)) + 2 * labels.QUIET_ZONE_MODULES) * module
	assert total_px <= max_width * dpi / 25.4
	assert [length // module for length in lengths] == labels.code128_widths(text)


# --- documents


class RecordingPage:
	"""Stands in for PagePainter and records what would be drawn."""

	def __init__(self):
		self.texts, self.boxes, self.barcodes = [], [], []

	def text(self, x, y, width, height, text, point_size, bold=False, color=None, align=None):
		self.texts.append(text)

	def box(self, x, y, width, height, color=None):
		self.boxes.append((x, y))

	def barcode(self, x, y, height, text, max_width):
		self.barcodes.append((round(x, 3), round(y, 3), text, max_width))


def entries(count):
	return [ScanSheetEntry(f"Item {n}", "Produce", labels_code(n)) for n in range(1, count + 1)]


def labels_code(n):
	return f"FB{n:05d}"


def test_label_document_pages_and_title():
	document = LabelDocument("Apples (1 bag)", "FB00001", count=40)
	assert document.page_count == 2
	assert document.title == "Labels: Apples (1 bag)"
	assert LabelDocument("x", "FB00001", count=24, start=6).page_count == 1


def test_label_document_draws_each_label_on_its_own_page():
	document = LabelDocument("Apples (1 bag)", "FB00001", count=5, start=28)
	first, second = RecordingPage(), RecordingPage()
	document.paint_page(first, 0)
	document.paint_page(second, 1)
	assert len(first.barcodes) == 2
	assert len(second.barcodes) == 3
	pad = 2.5
	x28, y28 = AVERY_5160.cell(28)
	assert first.barcodes[0][:3] == (round(x28 + pad, 3), round(y28 + 7.5, 3), "FB00001")
	assert first.barcodes[0][3] <= AVERY_5160.cell_width - 2 * pad
	assert first.texts.count("Apples (1 bag)") == 2


def test_scan_sheet_document_draws_its_entries_with_title_and_page_numbers():
	document = ScanSheetDocument(entries(15), printed_on="2026-11-11")
	assert document.page_count == 2
	first, second = RecordingPage(), RecordingPage()
	document.paint_page(first, 0)
	document.paint_page(second, 1)
	assert [code for x, y, code, w in first.barcodes] == [labels_code(n) for n in range(1, 15)]
	assert [code for x, y, code, w in second.barcodes] == ["FB00015"]
	assert len(first.boxes) == 14
	assert "Scan sheet: items without barcodes" in first.texts
	assert any("2026-11-11" in text for text in first.texts)
	assert "Page 1 of 2" in first.texts
	assert "Page 2 of 2" in second.texts
	assert "Item 15" in second.texts and "Produce" in second.texts


def test_scan_sheet_barcodes_stay_inside_their_boxes():
	page = RecordingPage()
	ScanSheetDocument(entries(14), printed_on="2026-11-11").paint_page(page, 0)
	for (x, y, code, max_width), (box_x, box_y) in zip(page.barcodes, page.boxes):
		assert box_x < x and x + max_width < box_x + SCAN_SHEET.cell_width
		assert box_y < y and y + 11 < box_y + SCAN_SHEET.cell_height


# --- PDF output


def pdf_page_count(path):
	return len(re.findall(rb"/Type\s*/Page(?!s)", path.read_bytes()))


def test_save_scan_sheet_pdf(qapp, tmp_path):
	path = tmp_path / "scan sheet.pdf"
	save_pdf(path, ScanSheetDocument(entries(15), printed_on="2026-11-11"))
	assert path.read_bytes().startswith(b"%PDF")
	assert pdf_page_count(path) == 2


def test_save_labels_pdf(qapp, tmp_path):
	path = tmp_path / "labels.pdf"
	save_pdf(path, LabelDocument("Bread (1 loaf)", "FB00003", count=61, start=29))
	assert pdf_page_count(path) == 3


def test_long_names_do_not_break_drawing(qapp, tmp_path):
	long_name = "Grandma's famous homemade strawberry rhubarb jam, extra chunky, large jar " * 3
	path = tmp_path / "long.pdf"
	save_pdf(path, LabelDocument(long_name.strip(), "FB00004", count=3))
	save_pdf(tmp_path / "long sheet.pdf", ScanSheetDocument([ScanSheetEntry(long_name, long_name, "FB00004")], "2026-11-11"))
	assert pdf_page_count(path) == 1


# --- label options dialog


@pytest.fixture
def options_dialog(qapp):
	dialog = LabelOptionsDialog("Apples (1 bag)")
	yield dialog
	dialog.deleteLater()


def test_label_options_defaults_to_one_full_sheet(options_dialog):
	assert options_dialog.options() == (30, 0)
	assert options_dialog.sheets_label.text() == "Uses 1 sheet."


def test_label_options_count_sheets(options_dialog):
	options_dialog.count_box.setValue(40)
	assert options_dialog.sheets_label.text() == "Uses 2 sheets."
	options_dialog.count_box.setValue(24)
	options_dialog.start_box.setValue(7)
	assert options_dialog.options() == (24, 6)
	assert options_dialog.sheets_label.text() == "Uses 1 sheet."
	options_dialog.start_box.setValue(8)
	assert options_dialog.sheets_label.text() == "Uses 2 sheets."


def test_label_options_limits(options_dialog):
	assert options_dialog.start_box.maximum() == 30
	assert options_dialog.count_box.maximum() == 300
	assert not options_dialog.preview_button.autoDefault()


# --- lines and fills (guide 09a)


def test_line_and_fill_draw_where_expected(qapp):
	dpi = 254  # 10 pixels per millimetre
	image = QImage(400, 400, QImage.Format.Format_RGB32)
	image.fill(QColor("white"))
	painter = QPainter(image)
	page = PagePainter(painter, dpi)
	page.fill(2, 2, 10, 5, "#ff0000")  # 20..120 x 20..70 px
	page.line(0, 30, 40, 30, color="#000000", width=0.5)  # horizontal line at y = 300 px
	painter.end()
	assert image.pixelColor(70, 45) == QColor("#ff0000")
	assert image.pixelColor(130, 45) == QColor("white")
	assert image.pixelColor(200, 300).lightness() < 100
	assert image.pixelColor(200, 320) == QColor("white")


# --- PDFs in memory (guide 09b)


def test_pdf_bytes_builds_the_whole_pdf_in_memory(qapp):
	from foodbank.ui.printing import pdf_bytes

	data = pdf_bytes(LabelDocument("Apples", "FB00001", count=31))
	assert data.startswith(b"%PDF")
	assert data.rstrip().endswith(b"%%EOF")
	assert len(re.findall(rb"/Type\s*/Page(?!s)", data)) == 2


def test_save_pdf_raises_when_the_file_cannot_be_written(qapp, tmp_path):
	with pytest.raises(OSError):
		save_pdf(tmp_path / "no such folder" / "labels.pdf", LabelDocument("Apples", "FB00001", count=1))
