"""The Items tab: stock for each individual item, with linked cases counted toward the item inside."""

import logging
import sqlite3
from datetime import date
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
	QAbstractItemView,
	QCheckBox,
	QHBoxLayout,
	QHeaderView,
	QInputDialog,
	QLabel,
	QLineEdit,
	QPushButton,
	QTableWidget,
	QTableWidgetItem,
	QVBoxLayout,
	QWidget,
	QDialog,
)

from foodbank import inventory as inv
from foodbank.inventory import InventoryError, ItemStock
from foodbank.ui.common import GREEN, RED, set_font
from foodbank.ui.edit_item_dialog import EditItemDialog
from foodbank.inventory import InventoryError, ItemStock, Product
from foodbank.ui.common import GREEN, RED, set_font
from foodbank.ui.edit_item_dialog import EditItemDialog
from foodbank.ui.new_item_dialog import NewItemDialog
from foodbank.ui.printing import (
	Document,
	LabelDocument,
	LabelOptionsDialog,
	ScanSheetDocument,
	ScanSheetEntry,
	print_with_preview,
)


log = logging.getLogger(__name__)

MAX_COUNT = 99_999
COLUMNS = ["Item", "Category", "In stock", "Case sizes", "Barcode"]
CORRECTIONS_TEXT = "Count corrections for the whole category"


@dataclass(frozen=True)
class Row:
	"""One table row: an item, or a category's corrections that aren't tied to any item."""

	category_name: str
	quantity: int
	item: ItemStock | None = None  # None for a corrections row

	def matches(self, search: str) -> bool:
		if search in self.category_name.casefold():
			return True
		if self.item is None:
			return False
		return search in self.item.name.casefold() or search in self.item.barcode.casefold()


class ItemsScreen(QWidget):
	# Emitted when this screen changes stock (a count correction).
	stock_changed = Signal()
	# Emitted when this screen changes stock (a count correction or an item edit).
	stock_changed = Signal()
	# Emitted to ask the main window to show one item's history: (product id, item name).
	history_requested = Signal(int, str)


	def __init__(self, conn: sqlite3.Connection, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.rows: list[Row] = []

		title = QLabel("Items")
		set_font(title, 20, bold=True)
		self.summary_label = QLabel()
		set_font(self.summary_label, 14)
		header = QHBoxLayout()
		header.addWidget(title)
		header.addStretch()
		header.addWidget(self.summary_label)

		self.search_box = QLineEdit()
		self.search_box.setPlaceholderText("Find an item, category, or barcode (you can scan it)…")
		self.search_box.setClearButtonEnabled(True)
		set_font(self.search_box, 14)
		self.search_box.textChanged.connect(lambda: self._fill_table(self.selected_product_id()))
		self.show_archived_check = QCheckBox("Show archived categories")
		self.show_archived_check.toggled.connect(lambda: self.refresh())
		filters = QHBoxLayout()
		filters.addWidget(self.search_box, stretch=1)
		filters.addSpacing(16)
		filters.addWidget(self.show_archived_check)

		self.table = QTableWidget(0, len(COLUMNS))
		self.table.setHorizontalHeaderLabels(COLUMNS)
		self.table.verticalHeader().setVisible(False)
		self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
		self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
		self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
		set_font(self.table, 14)
		self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
		self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
		self.table.itemSelectionChanged.connect(self._update_buttons)
		self.table.itemDoubleClicked.connect(lambda cell: self.correct_count())

		self.count_button = QPushButton("Correct the count…")
		self.count_button.setMinimumHeight(48)
		set_font(self.count_button, 14)
		self.count_button.clicked.connect(self.correct_count)
		self.edit_button = QPushButton("Edit item…")
		self.history_button = QPushButton("Show history")
		for button in (self.edit_button, self.history_button):
			button.setMinimumHeight(48)
			set_font(button, 14)
		
		self.edit_button.clicked.connect(self.edit_item)
		self.history_button.clicked.connect(self.show_history)
		self.new_custom_button = QPushButton("New item without barcode…")
		self.scan_sheet_button = QPushButton("Print scan sheet…")
		self.labels_button = QPushButton("Print labels…")
		for button in (self.new_custom_button, self.scan_sheet_button, self.labels_button):
			button.setMinimumHeight(48)
			set_font(button, 14)
		self.new_custom_button.clicked.connect(self.new_custom_item)
		self.scan_sheet_button.clicked.connect(self.print_scan_sheet)
		self.labels_button.clicked.connect(self.print_labels)
		without_barcodes = QLabel("Items without barcodes")
		set_font(without_barcodes, 12, bold=True)

		help_text = QLabel(
			"Cases linked to an item count toward that item: scanning a case of 24 adds 24.\n\n"
			"Count corrections made for a whole category on the Stock tab appear on their own "
			"gray line, because they don't belong to any one item."
		)

		help_text.setWordWrap(True)
		help_text.setStyleSheet("color: #555;")
		help_text.setMaximumWidth(260)
		actions = QVBoxLayout()
		actions.addWidget(self.count_button)
		actions.addWidget(self.edit_button)
		actions.addWidget(self.history_button)
		actions.addSpacing(16)
		actions.addWidget(without_barcodes)
		actions.addWidget(self.new_custom_button)
		actions.addWidget(self.scan_sheet_button)
		actions.addWidget(self.labels_button)
		actions.addSpacing(12)
		actions.addWidget(help_text)
		actions.addStretch()

		middle = QHBoxLayout()
		middle.addWidget(self.table, stretch=1)
		middle.addSpacing(12)
		middle.addLayout(actions)

		self.status_label = QLabel()
		self.status_label.setWordWrap(True)
		set_font(self.status_label, 14)

		layout = QVBoxLayout(self)
		layout.setContentsMargins(24, 16, 24, 16)
		layout.addLayout(header)
		layout.addLayout(filters)
		layout.addLayout(middle, stretch=1)
		layout.addWidget(self.status_label)

		self.refresh()

	# --- Loading and displaying -----------------------------------------------------

	def refresh(self, select_product_id: int | None = None) -> None:
		"""Reload from the database. Keeps the current selection unless told otherwise."""
		if select_product_id is None:
			select_product_id = self.selected_product_id()
		include_archived = self.show_archived_check.isChecked()

		items_by_category: dict[int, list[ItemStock]] = {}
		for item in inv.list_item_stock(self.conn, include_archived=include_archived):
			items_by_category.setdefault(item.category_id, []).append(item)
		corrections = inv.list_category_corrections(self.conn)

		self.rows = []
		for category in inv.list_categories(self.conn, include_archived=include_archived):
			for item in items_by_category.get(category.id, []):
				self.rows.append(Row(category.name, item.quantity, item))
			if category.id in corrections:
				self.rows.append(Row(category.name, corrections[category.id]))

		item_count = sum(1 for row in self.rows if row.item is not None)
		self.summary_label.setText("1 item" if item_count == 1 else f"{item_count} items")
		self._fill_table(select_product_id)

	def _fill_table(self, select_product_id: int | None) -> None:
		search = self.search_box.text().strip().casefold()
		shown = [row for row in self.rows if row.matches(search)]

		self.table.setRowCount(len(shown))
		for index, row in enumerate(shown):
			item = row.item
			if item is not None:
				cells = [item.name, row.category_name, str(row.quantity), item.case_sizes, item.barcode]
			else:
				cells = [CORRECTIONS_TEXT, row.category_name, str(row.quantity), "", ""]
			for column, text in enumerate(cells):
				cell = QTableWidgetItem(text)
				if column == 2:
					cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
				if item is None:
					font = cell.font()
					font.setItalic(True)
					cell.setFont(font)
					cell.setForeground(QColor("gray"))
				elif item.archived:
					cell.setForeground(QColor("gray"))
				elif row.quantity < 0 and column == 2:
					cell.setForeground(QColor(RED))
				self.table.setItem(index, column, cell)
			self.table.item(index, 0).setData(Qt.ItemDataRole.UserRole, item.product_id if item else None)

		self.table.clearSelection()
		for index, row in enumerate(shown):
			if row.item is not None and row.item.product_id == select_product_id:
				self.table.selectRow(index)
		self._update_buttons()

	def selected_product_id(self) -> int | None:
		rows = self.table.selectionModel().selectedRows()
		if not rows:
			return None
		return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

	def selected_item(self) -> ItemStock | None:
		product_id = self.selected_product_id()
		return next(
			(row.item for row in self.rows if row.item is not None and row.item.product_id == product_id),
			None,
		)

	def _update_buttons(self) -> None:
		# Corrections rows can be selected, but there's nothing to do with them.
		has_item = self.selected_item() is not None
		for button in (self.count_button, self.edit_button, self.history_button, self.labels_button):
			button.setEnabled(has_item)


	def _show_status(self, message: str, color: str) -> None:
		self.status_label.setText(message)
		self.status_label.setStyleSheet(f"color: {color};")

	# --- Actions ---------------------------------------------------------------------

	def correct_count(self) -> None:
		item = self.selected_item()
		if item is None:
			return
		value = self._ask_int(
			"Correct the count",
			f'How many "{item.name}" are actually on the shelf right now?\n'
			"Count single items: a full case of 24 counts as 24.",
			max(item.quantity, 0),
			0,
			MAX_COUNT,
		)
		if value is None:
			return
		try:
			change = inv.adjust_item_to_count(self.conn, item.product_id, value, note="Shelf count")
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		if change is None:
			message = f'The count for "{item.name}" was already {value}. Nothing changed.'
		else:
			message = f'Count for "{item.name}" changed from {item.quantity} to {value}.'
		log.info("%s", message)
		self._show_status(message, GREEN)
		self.refresh(select_product_id=item.product_id)
		if change is not None:
			self.stock_changed.emit()

	def edit_item(self) -> None:
		item = self.selected_item()
		if item is None:
			return
		if not self._open_editor(item.product_id):
			return
		product = inv.get_product(self.conn, item.product_id)
		self._show_status(f'Saved changes to "{product.name}".', GREEN)
		self.refresh(select_product_id=item.product_id)
		self.stock_changed.emit()

	def show_history(self) -> None:
		item = self.selected_item()
		if item is not None:
			self.history_requested.emit(item.product_id, item.name)

	def new_custom_item(self) -> None:
		product = self._register_custom(inv.next_custom_code(self.conn))
		if product is None:
			return
		self._show_status(
			f'Created "{product.name}" with code {product.barcode}. '
			"Print the scan sheet again to add it to the sheet by the computer.",
			GREEN,
		)
		self.refresh(select_product_id=product.item_id)

	def print_scan_sheet(self) -> None:
		products = inv.list_custom_products(self.conn)
		if not products:
			self._show_status(
				'There are no items without barcodes yet. Use "New item without barcode…" first.', RED
			)
			return
		category_names = {c.id: c.name for c in inv.list_categories(self.conn, include_archived=True)}
		entries = [ScanSheetEntry(p.name, category_names[p.category_id], p.barcode) for p in products]
		self._preview(ScanSheetDocument(entries, printed_on=date.today().isoformat()))

	def print_labels(self) -> None:
		item = self.selected_item()
		if item is None:
			return
		options = self._ask_label_options(item.name)
		if options is None:
			return
		count, start = options
		self._preview(LabelDocument(item.name, item.barcode, count, start))


	# --- Dialogs (small methods, so tests can replace them) ---------------------------

	def _ask_int(self, title: str, label: str, value: int, minimum: int, maximum: int) -> int | None:
		number, ok = QInputDialog.getInt(self, title, label, value, minimum, maximum)
		return number if ok else None

	def _open_editor(self, product_id: int) -> bool:
		dialog = EditItemDialog(self.conn, product_id, parent=self)
		dialog.exec()
		return dialog.changed
	
	def _register_custom(self, code: str) -> Product | None:
		dialog = NewItemDialog(
			self.conn,
			code,
			save_text="Save",
			lookup_function=None,
			intro=(
				f"New item without a barcode. It will use the code <b>{code}</b>, "
				"which you can print on the scan sheet or on labels."
			),
			parent=self,
		)
		dialog.exec()
		return dialog.product

	def _ask_label_options(self, item_name: str) -> tuple[int, int] | None:
		dialog = LabelOptionsDialog(item_name, parent=self)
		if dialog.exec() != QDialog.DialogCode.Accepted.value:
			return None
		return dialog.options()

	def _preview(self, document: Document) -> None:
		print_with_preview(self, document)

