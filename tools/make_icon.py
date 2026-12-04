"""Draw the program's icon and save it as foodbank/resources/icon.ico.

Run once from the project folder:  python tools/make_icon.py
The .ico file is committed, so this only needs running again to change the icon.
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

OUTPUT = Path(__file__).resolve().parent.parent / "foodbank" / "resources" / "icon.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
GREEN = QColor("#2e7d32")
WHITE = QColor("#ffffff")
# Bar and gap widths, in units, read left to right: bar, gap, bar, gap, ...
PATTERN = (2, 1, 1, 1, 1, 1, 2, 1, 1)


def draw(size: int) -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(Qt.GlobalColor.transparent)
	painter = QPainter(image)

	# A green tile with rounded corners.
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(GREEN)
	radius = size * 0.18
	painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

	# White barcode bars, lined up on whole pixels so they stay sharp when small.
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
	unit = max(1, int(size * 0.7 / sum(PATTERN)))
	x = (size - unit * sum(PATTERN)) // 2
	top = round(size * 0.25)
	height = size - 2 * top
	for index, width in enumerate(PATTERN):
		if index % 2 == 0:
			painter.fillRect(x, top, width * unit, height, WHITE)
		x += width * unit

	painter.end()
	return image


def png_bytes(image: QImage) -> bytes:
	buffer = QBuffer()
	buffer.open(QIODevice.OpenModeFlag.WriteOnly)
	image.save(buffer, "PNG")
	return bytes(buffer.data())


def ico_bytes(pngs: dict[int, bytes]) -> bytes:
	"""Pack PNG images into one .ico file (the format Windows uses for program icons)."""
	header = struct.pack("<HHH", 0, 1, len(pngs))  # reserved, type 1 = icon, image count
	offset = len(header) + 16 * len(pngs)
	entries = b""
	images = b""
	for size, png in pngs.items():
		# Width and height are stored in one byte each, where 0 means 256.
		entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(images))
		images += png
	return header + entries + images


def main() -> int:
	app = QGuiApplication(sys.argv)
	pngs = {size: png_bytes(draw(size)) for size in SIZES}
	OUTPUT.parent.mkdir(exist_ok=True)
	OUTPUT.write_bytes(ico_bytes(pngs))
	print(f"Saved {OUTPUT}")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
