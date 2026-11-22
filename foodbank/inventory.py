"""Inventory rules: categories, products, stock movements and stock levels.

This is the layer the UI calls. It never imports Qt, so all of it can be tested
with plain pytest. When a request breaks an inventory rule, functions raise
InventoryError with a message that can be shown to the user as-is.
"""

import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from foodbank import barcodes, db
from foodbank.db import atomic

MAX_NAME_LENGTH = 100
MAX_NOTE_LENGTH = 500


class InventoryError(Exception):
	"""A request that breaks an inventory rule. The message is written for the user."""


class Reason(StrEnum):
	DONATION = "donation"
	DISTRIBUTED = "distributed"
	DISCARDED = "discarded"
	ADJUSTMENT = "adjustment"
	MISC = "misc"


ADD_REASONS = (Reason.DONATION, Reason.MISC)
REMOVE_REASONS = (Reason.DISTRIBUTED, Reason.DISCARDED, Reason.MISC)


# --- Data returned to callers -------------------------------------------------


@dataclass(frozen=True)
class Category:
	id: int
	name: str
	low_stock_threshold: int
	archived: bool
	created_at: str

	@classmethod
	def from_row(cls, row: sqlite3.Row) -> "Category":
		return cls(
			id=row["id"],
			name=row["name"],
			low_stock_threshold=row["low_stock_threshold"],
			archived=bool(row["archived"]),
			created_at=row["created_at"],
		)


@dataclass(frozen=True)
class Product:
	id: int
	barcode: str
	name: str
	category_id: int
	units_per_scan: int
	is_custom: bool
	created_at: str
	contains_product_id: int | None = None

	@property
	def item_id(self) -> int:
		"""The item this barcode counts toward: itself, or for a linked case, the item inside."""
		return self.contains_product_id if self.contains_product_id is not None else self.id


	@classmethod
	def from_row(cls, row: sqlite3.Row) -> "Product":
		return cls(
			id=row["id"],
			barcode=row["barcode"],
			name=row["name"],
			category_id=row["category_id"],
			units_per_scan=row["units_per_scan"],
			is_custom=bool(row["is_custom"]),
			created_at=row["created_at"],
			contains_product_id=row["contains_product_id"],
		)


@dataclass(frozen=True)
class Transaction:
	id: int
	timestamp: str
	category_id: int
	category_name: str
	product_id: int | None
	product_name: str | None
	quantity: int
	reason: Reason
	note: str | None
	voided: bool

	@classmethod
	def from_row(cls, row: sqlite3.Row) -> "Transaction":
		return cls(
			id=row["id"],
			timestamp=row["timestamp"],
			category_id=row["category_id"],
			category_name=row["category_name"],
			product_id=row["product_id"],
			product_name=row["product_name"],
			quantity=row["quantity"],
			reason=Reason(row["reason"]),
			note=row["note"],
			voided=bool(row["voided"]),
		)


@dataclass(frozen=True)
class StockLevel:
	category_id: int
	name: str
	low_stock_threshold: int
	quantity: int
	archived: bool = False

	@property
	def is_low(self) -> bool:
		"""At or below the warning level. A threshold of 0 means "never warn"."""
		return self.low_stock_threshold > 0 and self.quantity <= self.low_stock_threshold

@dataclass(frozen=True)
class ItemStock:
	product_id: int
	name: str
	barcode: str
	category_id: int
	category_name: str
	quantity: int
	case_sizes: str  # sizes of the cases linked to this item, e.g. "24, 12"; "" if none
	archived: bool = False  # True when the item's category is archived

@dataclass(frozen=True)
class TransactionFilter:
	"""Which entries the History tab asks for. Every field is optional."""

	since: str | None = None  # "YYYY-MM-DD": only entries from this day onward
	category_id: int | None = None
	reason: Reason | None = None
	item_id: int | None = None  # an item's own entries plus those of barcodes linked to it
	search: str = ""  # matched against item name, category name and note
	include_voided: bool = True


@dataclass(frozen=True)
class TransactionSummary:
	count: int  # entries matching the filter (including undone ones, if they're included)
	added: int  # total of positive entries that haven't been undone
	removed: int  # total of negative entries that haven't been undone, as a positive number


# Transactions are always read with their category and product names attached.
_TRANSACTION_SELECT = """
	SELECT t.id, t.timestamp, t.category_id, c.name AS category_name,
		t.product_id, p.name AS product_name,
		t.quantity, t.reason, t.note, t.voided
	FROM transactions t
	JOIN categories c ON c.id = t.category_id
	LEFT JOIN products p ON p.id = t.product_id
"""


# --- Input cleanup --------------------------------------------------------------


def _clean_name(name: str, what: str) -> str:
	"""Trim and collapse whitespace ("  Canned   corn " -> "Canned corn"), then validate."""
	cleaned = " ".join(name.split())
	if not cleaned:
		raise InventoryError(f"Please enter a {what} name.")
	if len(cleaned) > MAX_NAME_LENGTH:
		raise InventoryError(f"That {what} name is too long (the limit is {MAX_NAME_LENGTH} characters).")
	return cleaned


def _clean_note(note: str | None) -> str | None:
	"""Blank notes become None, so "no note" is always stored the same way."""
	if note is None or not note.strip():
		return None
	note = note.strip()
	if len(note) > MAX_NOTE_LENGTH:
		raise InventoryError(f"That note is too long (the limit is {MAX_NOTE_LENGTH} characters).")
	return note


def _normalize_barcode(barcode: str) -> str:
	try:
		return barcodes.normalize(barcode)
	except barcodes.InvalidBarcodeError as error:
		raise InventoryError(str(error)) from error


def _to_reason(reason: Reason | str) -> Reason:
	try:
		return Reason(reason)
	except ValueError:
		raise InventoryError(f'"{reason}" isn\'t a recognized reason.') from None


# --- Categories -------------------------------------------------------------------


def create_category(conn: sqlite3.Connection, name: str, low_stock_threshold: int = 0) -> Category:
	name = _clean_name(name, "category")
	if low_stock_threshold < 0:
		raise InventoryError("The low-stock level can't be negative.")
	if find_category_by_name(conn, name) is not None:
		raise InventoryError(f'A category named "{name}" already exists.')

	with atomic(conn):
		cursor = conn.execute(
			"INSERT INTO categories (name, low_stock_threshold, created_at) VALUES (?, ?, ?)",
			(name, low_stock_threshold, db.now()),
		)
	return get_category(conn, cursor.lastrowid)


def get_category(conn: sqlite3.Connection, category_id: int) -> Category:
	row = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
	if row is None:
		raise InventoryError(f"Category #{category_id} doesn't exist.")
	return Category.from_row(row)


def find_category_by_name(conn: sqlite3.Connection, name: str) -> Category | None:
	"""Case-insensitive, because the name column is COLLATE NOCASE."""
	cleaned = " ".join(name.split())
	row = conn.execute("SELECT * FROM categories WHERE name = ?", (cleaned,)).fetchone()
	return Category.from_row(row) if row else None


def list_categories(conn: sqlite3.Connection, include_archived: bool = False) -> list[Category]:
	rows = conn.execute(
		"SELECT * FROM categories WHERE archived = 0 OR ? ORDER BY name",
		(include_archived,),
	)
	return [Category.from_row(row) for row in rows]


def set_low_stock_threshold(conn: sqlite3.Connection, category_id: int, threshold: int) -> Category:
	if threshold < 0:
		raise InventoryError("The low-stock level can't be negative.")
	get_category(conn, category_id)  # raises if it doesn't exist
	with atomic(conn):
		conn.execute("UPDATE categories SET low_stock_threshold = ? WHERE id = ?", (threshold, category_id))
	return get_category(conn, category_id)


def rename_category(conn: sqlite3.Connection, category_id: int, new_name: str) -> Category:
	new_name = _clean_name(new_name, "category")
	get_category(conn, category_id)
	existing = find_category_by_name(conn, new_name)
	if existing is not None and existing.id != category_id:
		raise InventoryError(
			f'A category named "{existing.name}" already exists. To combine the two, use Merge instead.'
		)
	with atomic(conn):
		conn.execute("UPDATE categories SET name = ? WHERE id = ?", (new_name, category_id))
	return get_category(conn, category_id)


def archive_category(conn: sqlite3.Connection, category_id: int) -> Category:
	"""Hide a category we no longer stock. Only allowed when its count is 0."""
	category = get_category(conn, category_id)
	stock = get_stock(conn, category_id)
	if stock != 0:
		raise InventoryError(
			f'"{category.name}" still shows {stock} in stock. Correct the count to 0 first, then archive it.'
		)
	with atomic(conn):
		conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (category_id,))
	return get_category(conn, category_id)


def restore_category(conn: sqlite3.Connection, category_id: int) -> Category:
	get_category(conn, category_id)
	with atomic(conn):
		conn.execute("UPDATE categories SET archived = 0 WHERE id = ?", (category_id,))
	return get_category(conn, category_id)


def merge_categories(conn: sqlite3.Connection, source_id: int, target_id: int) -> Category:
	"""Move every item and history entry from one category into another, then delete the empty one.

	Returns the target category. The combined stock is the sum of both.
	"""
	if source_id == target_id:
		raise InventoryError("A category can't be merged into itself.")
	source = get_category(conn, source_id)
	target = get_category(conn, target_id)
	with atomic(conn):
		conn.execute("UPDATE products SET category_id = ? WHERE category_id = ?", (target.id, source.id))
		conn.execute("UPDATE transactions SET category_id = ? WHERE category_id = ?", (target.id, source.id))
		conn.execute("DELETE FROM categories WHERE id = ?", (source.id,))
		# Merging into an archived category means it's in use again.
		conn.execute("UPDATE categories SET archived = 0 WHERE id = ?", (target.id,))
	return get_category(conn, target.id)


# --- Products ---------------------------------------------------------------------


def create_product(
	conn: sqlite3.Connection,
	barcode: str,
	name: str,
	category_id: int,
	units_per_scan: int = 1,
	is_custom: bool = False,
	contains_product_id: int | None = None,
) -> Product:
	code = _normalize_barcode(barcode)
	name = _clean_name(name, "product")
	if units_per_scan < 1:
		raise InventoryError("Items per scan must be at least 1.")
	category = get_category(conn, category_id)
	if category.archived:
		raise InventoryError(
			f'The category "{category.name}" is archived. Restore it first, or choose another category.'
		)
	if find_product_by_barcode(conn, code) is not None:
		raise InventoryError(f"Barcode {code} is already registered to another item.")
	if contains_product_id is not None:
		_check_case_contents(conn, contains_product_id, category_id)

	with atomic(conn):
		cursor = conn.execute(
			"INSERT INTO products (barcode, name, category_id, units_per_scan, is_custom, created_at, contains_product_id) "
			"VALUES (?, ?, ?, ?, ?, ?, ?)",
			(code, name, category_id, units_per_scan, is_custom, db.now(), contains_product_id),
		)
	return get_product(conn, cursor.lastrowid)


def _check_case_contents(conn: sqlite3.Connection, item_id: int, category_id: int) -> Product:
	"""Make sure a case in category_id is allowed to hold the given item."""
	item = get_product(conn, item_id)  # raises if it doesn't exist
	if item.contains_product_id is not None:
		raise InventoryError(f'"{item.name}" is itself a case. Choose the single item it holds instead.')
	if item.category_id != category_id:
		raise InventoryError(f'A case must be in the same category as the item it holds ("{item.name}").')
	return item



def get_product(conn: sqlite3.Connection, product_id: int) -> Product:
	row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
	if row is None:
		raise InventoryError(f"Item #{product_id} doesn't exist.")
	return Product.from_row(row)


def find_product_by_barcode(conn: sqlite3.Connection, barcode: str) -> Product | None:
	"""Look up a scanned barcode. Returns None if it hasn't been registered yet."""
	code = _normalize_barcode(barcode)
	row = conn.execute("SELECT * FROM products WHERE barcode = ?", (code,)).fetchone()
	return Product.from_row(row) if row else None

def register_product(
	conn: sqlite3.Connection,
	barcode: str,
	name: str,
	category_name: str,
	units_per_scan: int = 1,
	contains_product_id: int | None = None,
) -> Product:
	"""Register a new barcode.

	Normally the category is looked up by name, and created (or restored from the
	archive) if needed. A case that holds a registered item always goes in that
	item's category, so category_name is ignored for it.

	All or nothing: if the product can't be created, a category created for it is rolled back too.
	"""
	is_custom = barcodes.is_custom_code(_normalize_barcode(barcode))
	with atomic(conn):
		if contains_product_id is not None:
			category = get_category(conn, get_product(conn, contains_product_id).category_id)
		else:
			category = find_category_by_name(conn, category_name)
			if category is None:
				category = create_category(conn, category_name)
		if category.archived:
			category = restore_category(conn, category.id)
		return create_product(
			conn, barcode, name, category.id, units_per_scan, is_custom, contains_product_id
		)


def list_linked_products(conn: sqlite3.Connection, item_id: int) -> list[Product]:
	"""Barcodes that count toward this item (its linked cases and second barcodes)."""
	rows = conn.execute(
		"SELECT * FROM products WHERE contains_product_id = ? ORDER BY name COLLATE NOCASE",
		(item_id,),
	)
	return [Product.from_row(row) for row in rows]

def next_custom_code(conn: sqlite3.Connection) -> str:
	"""The next unused code for an item without a barcode: FB00001, FB00002, …"""
	rows = conn.execute("SELECT barcode FROM products WHERE barcode LIKE ?", (barcodes.CUSTOM_PREFIX + "%",))
	numbers = [barcodes.custom_code_number(row["barcode"]) for row in rows]
	highest = max((number for number in numbers if number is not None), default=0)
	return barcodes.custom_code(highest + 1)


def list_custom_products(conn: sqlite3.Connection) -> list[Product]:
	"""Barcodes we made ourselves, in categories that aren't archived, by category then name."""
	rows = conn.execute(
		"""
		SELECT p.* FROM products p
		JOIN categories c ON c.id = p.category_id
		WHERE p.is_custom = 1 AND c.archived = 0
		ORDER BY c.name, p.name COLLATE NOCASE
		"""
	)
	return [Product.from_row(row) for row in rows]

def update_product(
	conn: sqlite3.Connection,
	product_id: int,
	name: str,
	category_name: str,
	units_per_scan: int,
	contains_product_id: int | None = None,
) -> Product:
	"""Save edits to a registered barcode.

	- Moving to another category takes its history, and any barcodes linked to it, along.
	- A barcode that counts toward another item always goes in that item's category,
	  so category_name is ignored for it.
	- Changing units_per_scan only affects future scans.
	"""
	product = get_product(conn, product_id)
	name = _clean_name(name, "product")
	if units_per_scan < 1:
		raise InventoryError("Items per scan must be at least 1.")

	with atomic(conn):
		if contains_product_id is not None:
			if contains_product_id == product.id:
				raise InventoryError("A barcode can't count toward itself.")
			if list_linked_products(conn, product.id):
				raise InventoryError(
					f'Other barcodes count toward "{product.name}", so it can\'t count toward another item.'
				)
			item = get_product(conn, contains_product_id)
			if item.contains_product_id is not None:
				raise InventoryError(f'"{item.name}" counts toward another item itself. Choose that item instead.')
			category = get_category(conn, item.category_id)
		else:
			category = _category_for_name(conn, category_name)
		if category.archived:
			category = restore_category(conn, category.id)

		if category.id != product.category_id:
			_move_to_category(conn, product.id, category.id)
		conn.execute(
			"UPDATE products SET name = ?, units_per_scan = ?, contains_product_id = ? WHERE id = ?",
			(name, units_per_scan, contains_product_id, product.id),
		)
	return get_product(conn, product.id)


def _category_for_name(conn: sqlite3.Connection, name: str) -> Category:
	"""The category with this name, created if there isn't one yet."""
	category = find_category_by_name(conn, name)
	return category if category is not None else create_category(conn, name)


def _move_to_category(conn: sqlite3.Connection, product_id: int, category_id: int) -> None:
	"""Move a barcode, the barcodes linked to it, and all of their entries to another category."""
	conn.execute(
		"UPDATE transactions SET category_id = ? WHERE product_id IN "
		"(SELECT id FROM products WHERE id = ? OR contains_product_id = ?)",
		(category_id, product_id, product_id),
	)
	conn.execute(
		"UPDATE products SET category_id = ? WHERE id = ? OR contains_product_id = ?",
		(category_id, product_id, product_id),
	)


# --- Stock movements --------------------------------------------------------------


def add_stock(
	conn: sqlite3.Connection,
	product_id: int,
	count: int = 1,
	reason: Reason | str = Reason.DONATION,
	note: str | None = None,
) -> Transaction:
	"""Record `count` scans of a product coming in."""
	reason = _to_reason(reason)
	if reason not in ADD_REASONS:
		raise InventoryError(f'"{reason}" can\'t be used when adding items.')
	return _record_product_movement(conn, product_id, count, +1, reason, note)


def remove_stock(
	conn: sqlite3.Connection,
	product_id: int,
	count: int = 1,
	reason: Reason | str = Reason.DISTRIBUTED,
	note: str | None = None,
) -> Transaction:
	"""Record `count` scans of a product going out. Stock is allowed to go negative."""
	reason = _to_reason(reason)
	if reason not in REMOVE_REASONS:
		raise InventoryError(f'"{reason}" can\'t be used when removing items.')
	return _record_product_movement(conn, product_id, count, -1, reason, note)


def _record_product_movement(
	conn: sqlite3.Connection,
	product_id: int,
	count: int,
	sign: int,
	reason: Reason,
	note: str | None,
) -> Transaction:
	if count < 1:
		raise InventoryError("The amount must be at least 1.")
	note = _clean_note(note)
	if reason == Reason.MISC and note is None:
		raise InventoryError('Please add a short note explaining this "misc" entry.')
	product = get_product(conn, product_id)

	quantity = sign * count * product.units_per_scan
	with atomic(conn):
		# An item from an archived category is being stocked again, so un-archive it.
		conn.execute("UPDATE categories SET archived = 0 WHERE id = ?", (product.category_id,))
		return _insert_transaction(conn, product.category_id, product.id, quantity, reason, note)




def adjust_to_count(
	conn: sqlite3.Connection,
	category_id: int,
	actual_count: int,
	note: str | None = None,
) -> Transaction | None:
	"""Set a category's stock to what's really on the shelf.

	Records the difference as an adjustment. Returns None if the count was already right.
	"""
	if actual_count < 0:
		raise InventoryError("A shelf count can't be negative.")
	get_category(conn, category_id)  # raises if it doesn't exist
	note = _clean_note(note)

	# Read the current stock and write the correction in one transaction, so the
	# difference is calculated from exactly the stock it's correcting.
	with atomic(conn):
		difference = actual_count - get_stock(conn, category_id)
		if difference == 0:
			return None
		return _insert_transaction(conn, category_id, None, difference, Reason.ADJUSTMENT, note)


def _insert_transaction(
	conn: sqlite3.Connection,
	category_id: int,
	product_id: int | None,
	quantity: int,
	reason: Reason,
	note: str | None,
) -> Transaction:
	with atomic(conn):
		cursor = conn.execute(
			"INSERT INTO transactions (timestamp, category_id, product_id, quantity, reason, note) "
			"VALUES (?, ?, ?, ?, ?, ?)",
			(db.now(), category_id, product_id, quantity, reason.value, note),
		)
	return get_transaction(conn, cursor.lastrowid)


def void_transaction(conn: sqlite3.Connection, transaction_id: int) -> Transaction:
	"""Undo an entry. It stays in the history, marked as voided, but no longer counts."""
	transaction = get_transaction(conn, transaction_id)
	if transaction.voided:
		raise InventoryError("That entry has already been undone.")
	with atomic(conn):
		conn.execute("UPDATE transactions SET voided = 1 WHERE id = ?", (transaction_id,))
	return get_transaction(conn, transaction_id)

def restore_transaction(conn: sqlite3.Connection, transaction_id: int) -> Transaction:
	"""Bring back an entry that was undone."""
	transaction = get_transaction(conn, transaction_id)
	if not transaction.voided:
		raise InventoryError("That entry hasn't been undone.")
	with atomic(conn):
		conn.execute("UPDATE transactions SET voided = 0 WHERE id = ?", (transaction_id,))
	return get_transaction(conn, transaction_id)

def get_transaction(conn: sqlite3.Connection, transaction_id: int) -> Transaction:
	row = conn.execute(_TRANSACTION_SELECT + " WHERE t.id = ?", (transaction_id,)).fetchone()
	if row is None:
		raise InventoryError(f"Entry #{transaction_id} doesn't exist.")
	return Transaction.from_row(row)


def list_recent_transactions(conn: sqlite3.Connection, limit: int = 20) -> list[Transaction]:
	"""Newest first, including voided entries (the UI shows those crossed out)."""
	rows = conn.execute(_TRANSACTION_SELECT + " ORDER BY t.id DESC LIMIT ?", (limit,))
	return [Transaction.from_row(row) for row in rows]


# --- Stock levels -----------------------------------------------------------------


def get_stock(conn: sqlite3.Connection, category_id: int) -> int:
	row = conn.execute(
		"SELECT COALESCE(SUM(quantity), 0) FROM transactions WHERE category_id = ? AND voided = 0",
		(category_id,),
	).fetchone()
	return row[0]


def list_stock_levels(conn: sqlite3.Connection, include_archived: bool = False) -> list[StockLevel]:
	"""Every category with its current stock, alphabetically. Categories with no stock show 0."""
	rows = conn.execute(
		"""
		SELECT c.id AS category_id, c.name, c.low_stock_threshold, c.archived, COALESCE(SUM(t.quantity), 0) AS quantity

		FROM categories c
		LEFT JOIN transactions t ON t.category_id = c.id AND t.voided = 0
		WHERE c.archived = 0 OR ?
		GROUP BY c.id
		ORDER BY c.name
		""",
		(include_archived,),
	)
	return [
		StockLevel(
			category_id=row["category_id"],
			name=row["name"],
			low_stock_threshold=row["low_stock_threshold"],
			quantity=row["quantity"],
			archived=bool(row["archived"]),
		)
		for row in rows
	]

# --- Item stock ---------------------------------------------------------------------


def list_case_targets(conn: sqlite3.Connection) -> list[Product]:
	"""Items a case can be linked to: single items (not cases) in categories that aren't archived."""
	rows = conn.execute(
		"""
		SELECT p.* FROM products p
		JOIN categories c ON c.id = p.category_id
		WHERE p.contains_product_id IS NULL AND p.units_per_scan = 1 AND c.archived = 0
		ORDER BY p.name COLLATE NOCASE
		"""
	)
	return [Product.from_row(row) for row in rows]


def get_item_stock(conn: sqlite3.Connection, product_id: int) -> int:
	"""Stock of the item this product counts toward, including every case linked to it."""
	item_id = get_product(conn, product_id).item_id
	row = conn.execute(
		"""
		SELECT COALESCE(SUM(t.quantity), 0)
		FROM transactions t
		JOIN products p ON p.id = t.product_id
		WHERE t.voided = 0 AND (p.id = ? OR p.contains_product_id = ?)
		""",
		(item_id, item_id),
	).fetchone()
	return row[0]


def list_item_stock(conn: sqlite3.Connection, include_archived: bool = False) -> list[ItemStock]:
	"""Every item (linked cases are counted inside their item), alphabetically."""
	rows = conn.execute(
		"""
		SELECT i.id AS product_id, i.name, i.barcode, i.category_id,
			c.name AS category_name, c.archived,
			COALESCE(SUM(t.quantity), 0) AS quantity,
			(SELECT GROUP_CONCAT(cs.units_per_scan, ', ') FROM products cs
				WHERE cs.contains_product_id = i.id) AS case_sizes
		FROM products i
		JOIN categories c ON c.id = i.category_id
		LEFT JOIN products p ON p.id = i.id OR p.contains_product_id = i.id
		LEFT JOIN transactions t ON t.product_id = p.id AND t.voided = 0
		WHERE i.contains_product_id IS NULL AND (c.archived = 0 OR ?)
		GROUP BY i.id
		ORDER BY i.name COLLATE NOCASE
		""",
		(include_archived,),
	)
	return [
		ItemStock(
			product_id=row["product_id"],
			name=row["name"],
			barcode=row["barcode"],
			category_id=row["category_id"],
			category_name=row["category_name"],
			quantity=row["quantity"],
			case_sizes=row["case_sizes"] or "",
			archived=bool(row["archived"]),
		)
		for row in rows
	]


def list_category_corrections(conn: sqlite3.Connection) -> dict[int, int]:
	"""Net count corrections made for whole categories (not tied to an item), by category id.

	Categories whose corrections add up to 0 are left out.
	"""
	rows = conn.execute(
		"""
		SELECT category_id, SUM(quantity) AS quantity
		FROM transactions
		WHERE product_id IS NULL AND voided = 0
		GROUP BY category_id
		HAVING SUM(quantity) <> 0
		"""
	)
	return {row["category_id"]: row["quantity"] for row in rows}


def adjust_item_to_count(
	conn: sqlite3.Connection,
	product_id: int,
	actual_count: int,
	note: str | None = None,
) -> Transaction | None:
	"""Set one item's stock to what's really on the shelf (in single items).

	Passing a linked case corrects the item inside it. Returns None if the count was already right.
	"""
	if actual_count < 0:
		raise InventoryError("A shelf count can't be negative.")
	item = get_product(conn, get_product(conn, product_id).item_id)
	note = _clean_note(note)
	with atomic(conn):
		difference = actual_count - get_item_stock(conn, item.id)
		if difference == 0:
			return None
		return _insert_transaction(conn, item.category_id, item.id, difference, Reason.ADJUSTMENT, note)

# --- History ------------------------------------------------------------------------


def list_transactions(
	conn: sqlite3.Connection,
	filters: TransactionFilter = TransactionFilter(),
	limit: int = 500,
) -> list[Transaction]:
	"""Entries matching the filters, newest first."""
	where, params = _filter_sql(filters)
	rows = conn.execute(_TRANSACTION_SELECT + where + " ORDER BY t.id DESC LIMIT ?", (*params, limit))
	return [Transaction.from_row(row) for row in rows]


def summarize_transactions(
	conn: sqlite3.Connection,
	filters: TransactionFilter = TransactionFilter(),
) -> TransactionSummary:
	"""How many entries match the filters, and how much they added and removed in total."""
	where, params = _filter_sql(filters)
	row = conn.execute(
		"""
		SELECT COUNT(*) AS count,
			COALESCE(SUM(CASE WHEN t.voided = 0 AND t.quantity > 0 THEN t.quantity END), 0) AS added,
			COALESCE(SUM(CASE WHEN t.voided = 0 AND t.quantity < 0 THEN -t.quantity END), 0) AS removed
		FROM transactions t
		JOIN categories c ON c.id = t.category_id
		LEFT JOIN products p ON p.id = t.product_id
		"""
		+ where,
		params,
	).fetchone()
	return TransactionSummary(count=row["count"], added=row["added"], removed=row["removed"])


def _filter_sql(filters: TransactionFilter) -> tuple[str, list]:
	"""The WHERE clause and its ? parameters for a TransactionFilter.

	Only constant SQL fragments are joined into the string; every value is a parameter.
	"""
	clauses: list[str] = []
	params: list = []
	if filters.since is not None:
		clauses.append("t.timestamp >= ?")
		params.append(filters.since)
	if filters.category_id is not None:
		clauses.append("t.category_id = ?")
		params.append(filters.category_id)
	if filters.reason is not None:
		clauses.append("t.reason = ?")
		params.append(_to_reason(filters.reason).value)
	if filters.item_id is not None:
		clauses.append("(p.id = ? OR p.contains_product_id = ?)")
		params += [filters.item_id, filters.item_id]
	search = filters.search.strip().lower()
	if search:
		clauses.append(
			"(instr(lower(COALESCE(p.name, '')), ?) > 0"
			" OR instr(lower(c.name), ?) > 0"
			" OR instr(lower(COALESCE(t.note, '')), ?) > 0)"
		)
		params += [search, search, search]
	if not filters.include_voided:
		clauses.append("t.voided = 0")
	where = " WHERE " + " AND ".join(clauses) if clauses else ""
	return where, params
