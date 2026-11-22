import pytest

from foodbank import labels
from foodbank.labels import AVERY_5160, CODE128_PATTERNS, INCH, SCAN_SHEET


def decode(widths):
	"""Turn Code 128 widths back into text (set B), checking structure and checksum like a scanner would."""
	lookup = {pattern: value for value, pattern in enumerate(CODE128_PATTERNS)}
	assert len(widths) % 6 == 1, "6 widths per symbol, plus the stop symbol's extra bar"
	symbols = ["".join(map(str, widths[i:i + 6])) for i in range(0, len(widths) - 7, 6)]
	stop = "".join(map(str, widths[-7:]))
	values = [lookup[symbol] for symbol in symbols]
	assert lookup[stop] == labels.STOP
	assert values[0] == labels.START_B
	*data, checksum = values[1:]
	assert checksum == (values[0] + sum(position * value for position, value in enumerate(data, start=1))) % 103
	return "".join(chr(value + 32) for value in data)


# --- the pattern table


def test_table_has_every_symbol():
	assert len(CODE128_PATTERNS) == 107


def test_every_data_and_start_symbol_is_11_modules_of_3_bars_and_3_spaces():
	for pattern in CODE128_PATTERNS[:106]:
		assert len(pattern) == 6
		assert sum(int(width) for width in pattern) == 11
		assert all(1 <= int(width) <= 4 for width in pattern)


def test_stop_symbol_is_13_modules():
	stop = CODE128_PATTERNS[labels.STOP]
	assert len(stop) == 7
	assert sum(int(width) for width in stop) == 13


def test_patterns_are_all_different():
	assert len(set(CODE128_PATTERNS)) == 107


# --- encoding


@pytest.mark.parametrize("text", ["FB00001", "FB00042", "FB99999", "0036000291452", "Hello, World!", "a ~"])
def test_encoded_barcodes_decode_back_to_the_text(text):
	assert decode(labels.code128_widths(text)) == text


def test_known_encoding_of_fb00042():
	# START B, F, B, 0, 0, 0, 4, 2, checksum, STOP
	values = [104, 38, 34, 16, 16, 16, 20, 18]
	checksum = (104 + 38 * 1 + 34 * 2 + 16 * 3 + 16 * 4 + 16 * 5 + 20 * 6 + 18 * 7) % 103
	expected = "".join(CODE128_PATTERNS[v] for v in values + [checksum, 106])
	assert "".join(map(str, labels.code128_widths("FB00042"))) == expected


def test_widths_alternate_starting_with_a_bar_and_total_the_right_modules():
	widths = labels.code128_widths("FB00042")
	assert len(widths) == 9 * 6 + 7  # start + 7 characters + checksum = 9 symbols, then the 7-element stop
	assert sum(widths) == 9 * 11 + 13


@pytest.mark.parametrize("text", ["", "café", "tab\there", "line\nbreak"])
def test_unencodable_text_is_rejected(text):
	with pytest.raises(ValueError):
		labels.code128_widths(text)


def test_module_count_includes_quiet_zones():
	assert labels.module_count("FB00042") == sum(labels.code128_widths("FB00042")) + 20


def test_module_width_is_preferred_when_it_fits_and_shrinks_when_it_does_not():
	assert labels.module_width_for("FB00042", 100) == labels.PREFERRED_MODULE_MM
	modules = labels.module_count("FB00042")
	assert labels.module_width_for("FB00042", 30) == pytest.approx(30 / modules)
	assert labels.module_width_for("FB00042", 30) * modules <= 30


# --- layouts


def test_avery_5160_matches_the_label_sheet():
	assert AVERY_5160.per_page == 30
	assert (AVERY_5160.cell_width, AVERY_5160.cell_height) == (pytest.approx(66.675), pytest.approx(25.4))
	right_margin = AVERY_5160.page_width - (AVERY_5160.left + 2 * AVERY_5160.column_pitch + AVERY_5160.cell_width)
	bottom_margin = AVERY_5160.page_height - (AVERY_5160.top + 9 * AVERY_5160.row_pitch + AVERY_5160.cell_height)
	assert right_margin == pytest.approx(AVERY_5160.left)  # 3/16" on both sides
	assert bottom_margin == pytest.approx(AVERY_5160.top)  # 1/2" at top and bottom


def test_cells_fill_across_then_down():
	assert AVERY_5160.cell(0) == (pytest.approx(0.1875 * INCH), pytest.approx(0.5 * INCH))
	assert AVERY_5160.cell(2) == (pytest.approx(5.6875 * INCH), pytest.approx(0.5 * INCH))
	assert AVERY_5160.cell(3) == (pytest.approx(0.1875 * INCH), pytest.approx(1.5 * INCH))
	assert AVERY_5160.cell(29) == (pytest.approx(5.6875 * INCH), pytest.approx(9.5 * INCH))


@pytest.mark.parametrize("layout", [AVERY_5160, SCAN_SHEET])
def test_every_cell_is_on_the_page_and_cells_do_not_overlap(layout):
	assert layout.column_pitch >= layout.cell_width
	assert layout.row_pitch >= layout.cell_height
	last_x, last_y = layout.cell(layout.per_page - 1)
	assert last_x + layout.cell_width <= layout.page_width
	assert last_y + layout.cell_height <= layout.page_height


def test_place_skips_used_labels_and_continues_on_new_pages():
	positions = labels.place(5, AVERY_5160, start=28)
	assert [page for page, x, y in positions] == [0, 0, 1, 1, 1]
	assert positions[0][1:] == AVERY_5160.cell(28)
	assert positions[2][1:] == AVERY_5160.cell(0)


def test_place_nothing():
	assert labels.place(0, AVERY_5160) == []


@pytest.mark.parametrize("start", [-1, 30])
def test_place_rejects_bad_start(start):
	with pytest.raises(ValueError):
		labels.place(1, AVERY_5160, start=start)


@pytest.mark.parametrize(
	"count, start, pages",
	[(0, 0, 0), (1, 0, 1), (30, 0, 1), (31, 0, 2), (24, 6, 1), (25, 6, 2), (60, 0, 2), (61, 29, 3)],
)
def test_page_count(count, start, pages):
	assert labels.page_count(count, AVERY_5160, start) == pages


def test_scan_sheet_has_14_boxes_per_page():
	assert SCAN_SHEET.per_page == 14
	assert labels.page_count(15, SCAN_SHEET) == 2
