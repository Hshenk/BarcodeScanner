"""Code 128 barcodes and the page layouts for labels and the scan sheet.

No Qt here: just numbers. All distances are in millimetres.
"""

from dataclasses import dataclass

# Code 128 symbols, by value: widths of bar, space, bar, space, bar, space (in modules).
# 0-102 are data values, 103-105 are START A/B/C, and 106 is STOP (which has a 7th element).
CODE128_PATTERNS = """
	212222 222122 222221 121223 121322 131222 122213 122312 132212 221213
	221312 231212 112232 122132 122231 113222 123122 123221 223211 221132
	221231 213212 223112 312131 311222 321122 321221 312212 322112 322211
	212123 212321 232121 111323 131123 131321 112313 132113 132311 211313
	231113 231311 112133 112331 132131 113123 113321 133121 313121 211331
	231131 213113 213311 213131 311123 311321 331121 312113 312311 332111
	314111 221411 431111 111224 111422 121124 121421 141122 141221 112214
	112412 122114 122411 142112 142211 241211 221114 413111 241112 134111
	111242 121142 121241 114212 124112 124211 411212 421112 421211 212141
	214121 412121 111143 111341 131141 114113 114311 411113 411311 113141
	114131 311141 411131 211412 211214 211232 2331112
""".split()

START_B = 104
STOP = 106
QUIET_ZONE_MODULES = 10  # blank space required on each side of a barcode
PREFERRED_MODULE_MM = 0.33
MINIMUM_MODULE_MM = 0.19

INCH = 25.4


def code128_widths(text: str) -> list[int]:
	"""Bar and space widths (in modules) for text as a Code 128 barcode, starting with a bar.

	Uses character set B, which covers ordinary printable ASCII characters.
	"""
	if not text:
		raise ValueError("Can't make a barcode from empty text.")
	for character in text:
		if not 32 <= ord(character) <= 126:
			raise ValueError(f"Code 128 set B can't encode {character!r}.")
	values = [START_B] + [ord(character) - 32 for character in text]
	checksum = (values[0] + sum(position * value for position, value in enumerate(values[1:], start=1))) % 103
	symbols = values + [checksum, STOP]
	return [int(width) for symbol in symbols for width in CODE128_PATTERNS[symbol]]


def module_count(text: str) -> int:
	"""Total width of the barcode in modules, including both quiet zones."""
	return sum(code128_widths(text)) + 2 * QUIET_ZONE_MODULES


def module_width_for(text: str, max_width: float) -> float:
	"""The module width (mm) to use so the barcode fits in max_width (mm): as wide as allowed, up to the preferred width."""
	return min(PREFERRED_MODULE_MM, max_width / module_count(text))


@dataclass(frozen=True)
class SheetLayout:
	"""A page divided into equal cells (labels, or boxes on the scan sheet), filled across, then down."""

	name: str
	page_width: float
	page_height: float
	columns: int
	rows: int
	cell_width: float
	cell_height: float
	left: float  # left edge of the first column
	top: float  # top edge of the first row
	column_pitch: float  # distance from one column's left edge to the next one's
	row_pitch: float  # distance from one row's top edge to the next one's

	@property
	def per_page(self) -> int:
		return self.columns * self.rows

	def cell(self, index: int) -> tuple[float, float]:
		"""Top-left corner of the cell at this position on a page (0 = top left, then across)."""
		row, column = divmod(index, self.columns)
		return self.left + column * self.column_pitch, self.top + row * self.row_pitch


AVERY_5160 = SheetLayout(
	name='Avery 5160 or compatible: 30 labels, 1" × 2⅝"',
	page_width=8.5 * INCH,
	page_height=11 * INCH,
	columns=3,
	rows=10,
	cell_width=2.625 * INCH,
	cell_height=1 * INCH,
	left=0.1875 * INCH,
	top=0.5 * INCH,
	column_pitch=2.75 * INCH,
	row_pitch=1 * INCH,
)

SCAN_SHEET = SheetLayout(
	name="Scan sheet",
	page_width=8.5 * INCH,
	page_height=11 * INCH,
	columns=2,
	rows=7,
	cell_width=3.6 * INCH,
	cell_height=1.25 * INCH,
	left=0.5 * INCH,
	top=1.25 * INCH,  # leaves room for the title
	column_pitch=3.9 * INCH,
	row_pitch=1.35 * INCH,
)


def place(count: int, layout: SheetLayout, start: int = 0) -> list[tuple[int, float, float]]:
	"""Where `count` cells go: (page number, x, y) for each, skipping the first `start` cells of page 1."""
	if not 0 <= start < layout.per_page:
		raise ValueError(f"start must be between 0 and {layout.per_page - 1}.")
	positions = []
	for slot in range(start, start + count):
		page, index = divmod(slot, layout.per_page)
		x, y = layout.cell(index)
		positions.append((page, x, y))
	return positions


def page_count(count: int, layout: SheetLayout, start: int = 0) -> int:
	"""How many pages `count` cells need, when the first `start` cells of page 1 are skipped."""
	if count <= 0:
		return 0
	return (start + count - 1) // layout.per_page + 1
