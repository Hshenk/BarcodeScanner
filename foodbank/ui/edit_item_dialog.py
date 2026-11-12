"""The dialog for changing a registered barcode: name, category, items per scan, and what it counts toward."""

import logging
import sqlite3

from PySide6.QtWidgets import (
	QAbstractItemView,
	QDialog,
	QFormLayout,
	QHBoxLayout,
	QHeaderView,
	QLabel,
	QLayout,
	QLineEdit,
	QPushButton,
	QSpinBox,
	QTableWidget,
	QTableWidgetItem,
	QVBoxLayout,
	QWidget,
)

from foodbank import inventory as inv
from foodbank.inventory import InventoryError, Product
from foodbank.ui.common import BLUE, GREEN, RED, searchable_combo, set_font

log = logging.getLogger(__name__)

GRAY = "#555"
MAX_PER_SCAN = 999


class EditItemDialog(QDialog):
	def __init__(self, conn: sqlite3.Connection, product_id: int, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.product = inv.get_product(conn, product_id)
		# True once anything was saved, here or in an "Edit selected…" dialog opened from here.
		self.changed = False
		self._linked: list[Product] = []

		all_categories = inv.list_categories(conn, include_archived=True)
		self._category_names = {category.id: category.name for category in all_categories}
		active_names = [category.name for category in all_categories if not category.archived]
		self._targets = {
			self._target_label(item): item for item in inv.list_case_targets(conn) if item.id != self.product.id
		}
		current_target = None
		if self.product.contains_product_id is not None:
			current_target = inv.get_product(conn, self.product.contains_product_id)
			self._targets.setdefault(self._target_label(current_target), current_target)

		self.setWindowTitle("Edit item")
		self.setMinimumWidth(680)
		set_font(self, 14)

		intro = QLabel(f"Barcode: <b>{self.product.barcode}</b>")

		self.name_edit = QLineEdit(self.product.name)

		self.category_box = searchable_combo(active_names, "Pick one, or type a new category")
		self.category_box.setEditText(self._category_names[self.product.category_id])
		self.category_hint = QLabel()

		self.units_box = QSpinBox()
		self.units_box.setRange(1, MAX_PER_SCAN)
		self.units_box.setValue(self.product.units_per_scan)
		self.contains_box = searchable_combo(list(self._targets), "this item itself")
		if current_target is not None:
			self.contains_box.setEditText(self._target_label(current_target))
		self.counts_hint = QLabel()
		per_scan_row = QHBoxLayout()
		per_scan_row.addWidget(QLabel("Each scan counts as"))
		per_scan_row.addWidget(self.units_box)
		per_scan_row.addWidget(QLabel("×"))
		per_scan_row.addWidget(self.contains_box, stretch=1)

		history_note = QLabel(
			"Changing the number per scan only affects future scans. "
			'To fix counts already recorded, use "Correct the count".'
		)
		history_note.setWordWrap(True)
		history_note.setStyleSheet(f"color: {GRAY};")
		set_font(history_note, 11)

		# --- Barcodes that count toward this one (only shown when there are some)
		self.linked_table = QTableWidget(0, 3)
		self.linked_table.setHorizontalHeaderLabels(["Name", "Barcode", "Per scan"])
		self.linked_table.verticalHeader().setVisible(False)
		self.linked_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
		self.linked_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
		self.linked_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
		self.linked_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
		self.linked_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
		self.linked_table.setMaximumHeight(150)
		self.linked_table.itemSelectionChanged.connect(self._update_linked_button)
		self.linked_table.itemDoubleClicked.connect(lambda cell: self.edit_linked())
		self.edit_linked_button = QPushButton("Edit selected…")
		self.edit_linked_button.setAutoDefault(False)
		self.edit_linked_button.clicked.connect(self.edit_linked)
		linked_buttons = QHBoxLayout()
		linked_buttons.addStretch()
		linked_buttons.addWidget(self.edit_linked_button)
		self.linked_section = QWidget()
		linked_layout = QVBoxLayout(self.linked_section)
		linked_layout.setContentsMargins(0, 8, 0, 0)
		linked_layout.addWidget(QLabel("<b>Barcodes that count toward this item:</b>"))
		linked_layout.addWidget(self.linked_table)
		linked_layout.addLayout(linked_buttons)

		# --- Errors and buttons
		self.error_label = QLabel()
		self.error_label.setWordWrap(True)
		self.error_label.setStyleSheet(f"color: {RED}; font-weight: bold;")
		self.error_label.hide()
		self.cancel_button = QPushButton("Cancel")
		self.save_button = QPushButton("Save")
		self.save_button.setStyleSheet(f"background-color: {GREEN}; color: white; padding: 8px 18px;")
		for button in (self.cancel_button, self.save_button):
			button.setMinimumHeight(48)
			button.setAutoDefault(False)  # A scanner's Enter must never save this dialog.
			button.setDefault(False)
		self.cancel_button.clicked.connect(self.reject)
		self.save_button.clicked.connect(self.save)
		buttons = QHBoxLayout()
		buttons.addStretch()
		buttons.addWidget(self.cancel_button)
		buttons.addWidget(self.save_button)

		form = QFormLayout()
		form.addRow("Name:", self.name_edit)
		form.addRow("Category:", self._stacked(self.category_box, self.category_hint))
		form.addRow("Counting:", self._stacked(per_scan_row, self.counts_hint))

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addSpacing(8)
		layout.addLayout(form)
		layout.addWidget(history_note)
		layout.addWidget(self.linked_section)
		layout.addWidget(self.error_label)
		layout.addSpacing(8)
		layout.addLayout(buttons)

		self.category_box.editTextChanged.connect(self._update)
		self.units_box.valueChanged.connect(self._update)
		self.contains_box.editTextChanged.connect(self._update)
		self._load_linked()

	def _target_label(self, item: Product) -> str:
		return f"{item.name}  ·  {self._category_names[item.category_id]}"

	@staticmethod
	def _stacked(field: QWidget | QLayout, note: QLabel) -> QVBoxLayout:
		"""A field (widget or layout) with a small note underneath it."""
		note.setWordWrap(True)
		set_font(note, 11)
		column = QVBoxLayout()
		column.setSpacing(2)
		if isinstance(field, QLayout):
			column.addLayout(field)
		else:
			column.addWidget(field)
		column.addWidget(note)
		return column

	# --- Keeping the form consistent ---------------------------------------------------

	def _selected_target(self) -> Product | None:
		return self._targets.get(self.contains_box.currentText().strip())

	def _load_linked(self) -> None:
		self._linked = inv.list_linked_products(self.conn, self.product.id)
		self.linked_table.setRowCount(len(self._linked))
		for row, linked in enumerate(self._linked):
			for column, text in enumerate([linked.name, linked.barcode, str(linked.units_per_scan)]):
				self.linked_table.setItem(row, column, QTableWidgetItem(text))
		self.linked_section.setVisible(bool(self._linked))
		self._update_linked_button()
		self._update()

	def _update(self) -> None:
		"""Lock what can't change, and explain what saving will do."""
		target = self._selected_target()
		typed = self.contains_box.currentText().strip()
		units = self.units_box.value()

		self.contains_box.setEnabled(not self._linked)
		self.category_box.setEnabled(target is None)
		if target is not None:
			self.category_box.setEditText(self._category_names[target.category_id])
			self._set_note(
				self.counts_hint,
				f'Each scan adds {units} to "{target.name}". It\'s kept in that item\'s category.',
				BLUE,
			)
		elif typed:
			self._set_note(self.counts_hint, "Pick the item from the list, or leave it empty.", RED)
		elif self._linked:
			count = len(self._linked)
			others = "1 other barcode counts" if count == 1 else f"{count} other barcodes count"
			self._set_note(
				self.counts_hint,
				f"{others} toward this item (listed below), so it can't count toward another.",
				GRAY,
			)
		else:
			self._set_note(
				self.counts_hint,
				f"Each scan adds {units} to this item's own count. To count it toward "
				"another item (for example, if this is a case), pick that item.",
				GRAY,
			)

		cleaned = " ".join(self.category_box.currentText().split())
		current = self._category_names[self.product.category_id]
		known = {name.casefold() for name in self._category_names.values()}
		if target is not None or not cleaned or cleaned.casefold() == current.casefold():
			self._set_note(self.category_hint, "", GRAY)
		elif cleaned.casefold() in known:
			self._set_note(self.category_hint, "Its history moves along, so category totals stay correct.", BLUE)
		else:
			self._set_note(
				self.category_hint,
				f'"{cleaned}" is a new category and will be created. Its history moves along.',
				BLUE,
			)

	def _update_linked_button(self) -> None:
		self.edit_linked_button.setEnabled(bool(self.linked_table.selectionModel().selectedRows()))

	# --- Actions -------------------------------------------------------------------------

	def edit_linked(self) -> None:
		rows = self.linked_table.selectionModel().selectedRows()
		if not rows:
			return
		if self._open_editor(self._linked[rows[0].row()].id):
			self.changed = True
			self._load_linked()

	def save(self) -> None:
		contains_product_id = None
		if self.contains_box.currentText().strip():
			target = self._selected_target()
			if target is None:
				self._show_error("Pick the item from the list, or leave it empty.")
				return
			contains_product_id = target.id
		try:
			self.product = inv.update_product(
				self.conn,
				self.product.id,
				self.name_edit.text(),
				self.category_box.currentText(),
				self.units_box.value(),
				contains_product_id,
			)
		except InventoryError as error:
			self._show_error(str(error))
			return
		log.info("Updated %s: %r", self.product.barcode, self.product)
		self.changed = True
		self.accept()

	# --- Small helpers (the editor opener is separate so tests can replace it) ----------

	def _open_editor(self, product_id: int) -> bool:
		dialog = EditItemDialog(self.conn, product_id, parent=self)
		dialog.exec()
		return dialog.changed

	def _show_error(self, message: str) -> None:
		self.error_label.setText(message)
		self.error_label.show()

	@staticmethod
	def _set_note(label: QLabel, text: str, color: str) -> None:
		label.setText(text)
		label.setStyleSheet(f"color: {color};")
