"""What goes into the printouts and the Excel export. No Qt here: plain data built from the inventory."""

import csv
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from foodbank import db
from foodbank import inventory as inv
from foodbank.inventory import ItemStock, StockLevel

MENU_STYLE_KEY = "menu_style"
MENU_LIMITED_KEY = "menu_show_limited"
MENU_BY_CATEGORY = "categories"
MENU_BY_ITEM = "items"
CORRECTIONS_LABEL = "Count corrections for the whole category"


def needs_attention(level: StockLevel) -> bool:
	return not level.archived and (level.quantity < 0 or level.is_low)


def status_text(level: StockLevel) -> str:
	if level.archived:
		return "Archived"
	if level.quantity < 0:
		return "Below zero: count it"
	if level.is_low:
		return "Running low"
	return "OK"


def _items_by_category(conn: sqlite3.Connection) -> dict[int, list[ItemStock]]:
	grouped: dict[int, list[ItemStock]] = {}
	for item in inv.list_item_stock(conn):
		grouped.setdefault(item.category_id, []).append(item)
	return grouped


# --- Customer menu --------------------------------------------------------------------


@dataclass(frozen=True)
class MenuLine:
	text: str
	is_heading: bool = False
	limited: bool = False


def get_menu_options(conn: sqlite3.Connection) -> tuple[bool, bool]:
	"""The last-used menu options: (list items instead of categories, mark low stock as limited)."""
	by_items = db.get_setting(conn, MENU_STYLE_KEY, MENU_BY_CATEGORY) == MENU_BY_ITEM
	show_limited = db.get_setting(conn, MENU_LIMITED_KEY, "1") == "1"
	return by_items, show_limited


def save_menu_options(conn: sqlite3.Connection, by_items: bool, show_limited: bool) -> None:
	db.set_setting(conn, MENU_STYLE_KEY, MENU_BY_ITEM if by_items else MENU_BY_CATEGORY)
	db.set_setting(conn, MENU_LIMITED_KEY, "1" if show_limited else "0")


def menu_lines(conn: sqlite3.Connection, by_items: bool = False, show_limited: bool = True) -> list[MenuLine]:
	"""What's in stock right now, for clients: names only, never counts."""
	levels = inv.list_stock_levels(conn)
	if not by_items:
		return [MenuLine(level.name, limited=show_limited and level.is_low) for level in levels if level.quantity > 0]

	items = _items_by_category(conn)
	lines = []
	for level in levels:
		names = [item.name for item in items.get(level.category_id, []) if item.quantity > 0]
		if not names:
			continue
		lines.append(MenuLine(level.name, is_heading=True))
		lines += [MenuLine(name, limited=show_limited and level.is_low) for name in names]
	return lines


def layout_columns(lines: list[MenuLine], per_column: int, columns: int) -> list[list[list[MenuLine]]]:
	"""Pour lines into columns and pages: pages -> columns -> lines.

	A heading is never left as the last line of a column; it moves to the next column with its first line.
	"""
	if per_column < 2 or columns < 1:
		raise ValueError("Need at least 2 lines per column and 1 column.")
	pages: list[list[list[MenuLine]]] = []
	page: list[list[MenuLine]] = []
	column: list[MenuLine] = []

	for index, line in enumerate(lines):
		has_next = index + 1 < len(lines)
		needed = 2 if line.is_heading and has_next else 1
		if len(column) + needed > per_column:
			page.append(column)
			column = []
			if len(page) == columns:
				pages.append(page)
				page = []
		column.append(line)

	if column:
		page.append(column)
	if page:
		pages.append(page)
	return pages


# --- Stock report -----------------------------------------------------------------------


@dataclass(frozen=True)
class ReportRow:
	cells: tuple[str, ...]
	highlight: bool = False  # needs attention
	muted: bool = False  # secondary information, drawn in gray


@dataclass(frozen=True)
class Table:
	title: str
	columns: tuple[str, ...]
	widths: tuple[float, ...]  # share of the page width for each column; they add up to 1
	right_aligned: tuple[int, ...]  # indexes of the columns holding numbers
	rows: tuple[ReportRow, ...]


@dataclass(frozen=True)
class TableChunk:
	"""The part of a table that fits on one page."""

	table: Table
	rows: tuple[ReportRow, ...]
	continued: bool  # True if an earlier page already started this table


def stock_report_tables(conn: sqlite3.Connection) -> list[Table]:
	levels = inv.list_stock_levels(conn)
	category_rows = tuple(
		ReportRow(
			(
				level.name,
				str(level.quantity),
				str(level.low_stock_threshold) if level.low_stock_threshold else "—",
				status_text(level),
			),
			highlight=needs_attention(level),
		)
		for level in levels
	)

	items = _items_by_category(conn)
	corrections = inv.list_category_corrections(conn)
	item_rows: list[ReportRow] = []
	for level in levels:
		for item in items.get(level.category_id, []):
			item_rows.append(ReportRow((item.name, level.name, str(item.quantity))))
		if level.category_id in corrections:
			item_rows.append(ReportRow((CORRECTIONS_LABEL, level.name, str(corrections[level.category_id])), muted=True))

	none = ReportRow(("None yet",), muted=True)
	return [
		Table(
			"Categories",
			("Category", "In stock", "Warn at", "Status"),
			(0.46, 0.14, 0.14, 0.26),
			(1, 2),
			category_rows or (none,),
		),
		Table(
			"Items",
			("Item", "Category", "In stock"),
			(0.52, 0.34, 0.14),
			(2,),
			tuple(item_rows) or (none,),
		),
	]


def paginate(tables: list[Table], slots_per_page: int, heading_slots: int = 2) -> list[list[TableChunk]]:
	"""Split tables into pages of equal-height slots.

	Each chunk of a table takes heading_slots (title and column headings) plus one slot per row,
	and there's a one-slot gap after each table.
	"""
	if slots_per_page <= heading_slots:
		raise ValueError("A page must have room for a table heading and at least one row.")
	pages: list[list[TableChunk]] = []
	current: list[TableChunk] = []
	free = slots_per_page

	for table in tables:
		remaining = table.rows
		continued = False
		while True:
			if free < heading_slots + (1 if remaining else 0):
				pages.append(current)
				current, free = [], slots_per_page
			take = min(len(remaining), free - heading_slots)
			current.append(TableChunk(table, remaining[:take], continued))
			free -= heading_slots + take
			remaining = remaining[take:]
			continued = True
			if not remaining:
				break
		free -= 1  # gap after the table

	if current:
		pages.append(current)
	return pages


# --- Excel export -------------------------------------------------------------------------

EXPORT_COLUMNS = ["Category", "Item", "Item stock", "Category stock", "Warn at", "Status"]


def export_stock_csv(conn: sqlite3.Connection, path: Path) -> int:
	"""Write the current stock as a CSV file that Excel opens directly. Returns the number of rows written.

	One row per item (plus a row for any whole-category count corrections), with the category's
	totals repeated on each row so the sheet can be sorted and filtered freely.
	"""
	levels = inv.list_stock_levels(conn)
	items = _items_by_category(conn)
	corrections = inv.list_category_corrections(conn)

	rows: list[list] = []
	for level in levels:
		category = [_text(level.name)]
		totals = [level.quantity, level.low_stock_threshold or "", status_text(level)]
		category_items = items.get(level.category_id, [])
		for item in category_items:
			rows.append(category + [_text(item.name), item.quantity] + totals)
		if level.category_id in corrections:
			rows.append(category + [CORRECTIONS_LABEL, corrections[level.category_id]] + totals)
		if not category_items and level.category_id not in corrections:
			rows.append(category + ["", ""] + totals)

	with open(path, "w", newline="", encoding="utf-8-sig") as file:
		writer = csv.writer(file)
		writer.writerow(EXPORT_COLUMNS)
		writer.writerows(rows)
	return len(rows)


def _text(value: str) -> str:
	"""Stop Excel from treating text that starts like a formula ("=", "+", "-", "@") as one."""
	return "'" + value if value[:1] in ("=", "+", "-", "@") else value
