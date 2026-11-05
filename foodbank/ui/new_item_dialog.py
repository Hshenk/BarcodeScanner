"""The dialog shown when a scanned barcode isn't registered yet."""

import logging
import sqlite3
import threading
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
	QCheckBox,
	QComboBox,
	QCompleter,
	QDialog,
	QFormLayout,
	QHBoxLayout,
	QLabel,
	QLineEdit,
	QPushButton,
	QSpinBox,
	QVBoxLayout,
	QWidget,
)

from foodbank import inventory as inv
from foodbank import lookup
from foodbank.inventory import InventoryError, Product
from foodbank.ui.common import BLUE, GREEN, RED, set_font

log = logging.getLogger(__name__)

GRAY = "#555"
DEFAULT_CASE_SIZE = 12
MAX_CASE_SIZE = 999

LookupFunction = Callable[[str], str | None]


class _LookupSignals(QObject):
	"""Carries the lookup result from the background thread back to the main thread."""

	finished = Signal(str)


class NewItemDialog(QDialog):
	def __init__(
		self,
		conn: sqlite3.Connection,
		barcode: str,
		save_text: str = "Save",
		default_category_id: int | None = None,
		lookup_function: LookupFunction | None = lookup.lookup_product_name,
		parent: QWidget | None = None,
	) -> None:
		super().__init__(parent)
		self.conn = conn
		self.barcode = barcode
		self.product: Product | None = None
		self._categories = inv.list_categories(conn)

		self.setWindowTitle("New item")
		self.setMinimumWidth(640)
		set_font(self, 14)

		intro = QLabel(
			f"This barcode isn't in the system yet: <b>{barcode}</b><br>"
			"Describe it once, and it will be recognized from now on."
		)

		# --- Name
		self.name_edit = QLineEdit()
		self.name_edit.setPlaceholderText("For example: Canned corn, 15 oz")
		self.lookup_status = QLabel()

		# --- Category: pick an existing one, or type a new name
		self.category_box = QComboBox()
		self.category_box.setEditable(True)
		self.category_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
		self.category_box.addItems([category.name for category in self._categories])
		self.category_box.lineEdit().setPlaceholderText("Pick one, or type a new category")
		completer = self.category_box.completer()
		completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
		completer.setFilterMode(Qt.MatchFlag.MatchContains)
		completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
		self.category_hint = QLabel()
		self.category_box.editTextChanged.connect(self._update_category_hint)
		self._select_default_category(default_category_id)

		# --- Case size
		self.case_check = QCheckBox("This barcode is on a case or box of several items")
		self.units_box = QSpinBox()
		self.units_box.setRange(2, MAX_CASE_SIZE)
		self.units_box.setValue(DEFAULT_CASE_SIZE)
		self.units_box.setEnabled(False)
		self.case_check.toggled.connect(self.units_box.setEnabled)
		units_row = QHBoxLayout()
		units_row.addSpacing(28)
		units_row.addWidget(QLabel("Items in the case:"))
		units_row.addWidget(self.units_box)
		units_row.addStretch()

		# --- Errors and buttons
		self.error_label = QLabel()
		self.error_label.setWordWrap(True)
		self.error_label.setStyleSheet(f"color: {RED}; font-weight: bold;")
		self.error_label.hide()

		self.cancel_button = QPushButton("Cancel")
		self.save_button = QPushButton(save_text)
		self.save_button.setStyleSheet(f"background-color: {GREEN}; color: white; padding: 8px 18px;")
		for button in (self.cancel_button, self.save_button):
			button.setMinimumHeight(48)
			# No default button: a scanner's Enter must never save this dialog.
			button.setAutoDefault(False)
			button.setDefault(False)
		self.cancel_button.clicked.connect(self.reject)
		self.save_button.clicked.connect(self.save)
		buttons = QHBoxLayout()
		buttons.addStretch()
		buttons.addWidget(self.cancel_button)
		buttons.addWidget(self.save_button)

		# --- Layout
		form = QFormLayout()
		form.addRow("What is it?", self._stacked(self.name_edit, self.lookup_status))
		form.addRow("Category:", self._stacked(self.category_box, self.category_hint))
		form.addRow("", self.case_check)
		form.addRow("", units_row)

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addSpacing(8)
		layout.addLayout(form)
		layout.addWidget(self.error_label)
		layout.addSpacing(8)
		layout.addLayout(buttons)

		if lookup_function is not None and barcode.isdigit():
			self._start_lookup(lookup_function)
		self.name_edit.setFocus()

	@staticmethod
	def _stacked(widget: QWidget, note: QLabel) -> QVBoxLayout:
		"""A field with a small note underneath it."""
		note.setWordWrap(True)
		set_font(note, 11)
		column = QVBoxLayout()
		column.setSpacing(2)
		column.addWidget(widget)
		column.addWidget(note)
		return column

	# --- Category ----------------------------------------------------------------------

	def _select_default_category(self, category_id: int | None) -> None:
		ids = [category.id for category in self._categories]
		self.category_box.setCurrentIndex(ids.index(category_id) if category_id in ids else -1)
		self._update_category_hint(self.category_box.currentText())

	def _update_category_hint(self, text: str) -> None:
		cleaned = " ".join(text.split())
		existing = {category.name.casefold() for category in self._categories}
		if not cleaned:
			self._set_note(self.category_hint, "Pick a category, or type a name to create a new one.", GRAY)
		elif cleaned.casefold() in existing:
			self._set_note(self.category_hint, "", GRAY)
		else:
			self._set_note(self.category_hint, f'"{cleaned}" is a new category and will be created.', BLUE)

	# --- Online name lookup ------------------------------------------------------------

	def _start_lookup(self, lookup_function: LookupFunction) -> None:
		self._set_note(self.lookup_status, "Looking up the name online…", GRAY)
		signals = _LookupSignals()
		signals.finished.connect(self._lookup_finished)
		barcode = self.barcode

		def work() -> None:
			# Runs in the background thread: no widgets allowed in here!
			try:
				name = lookup_function(barcode)
			except Exception:
				log.exception("Name lookup for %s crashed", barcode)
				name = None
			signals.finished.emit(name or "")

		threading.Thread(target=work, name="name-lookup", daemon=True).start()

	def _lookup_finished(self, name: str) -> None:
		"""Runs in the main thread (Qt queues it there), so it's safe to update widgets."""
		if not name:
			self._set_note(self.lookup_status, "No name found online. Please type one.", GRAY)
		elif not self.name_edit.text().strip():
			self.name_edit.setText(name)
			self._set_note(self.lookup_status, "Name found online. Check it, and change it if you like.", GREEN)
		else:
			# They already started typing; don't overwrite their work.
			self._set_note(self.lookup_status, f"Name found online: {name}", GRAY)

	# --- Saving --------------------------------------------------------------------------

	def save(self) -> None:
		name = self.name_edit.text()
		if name.strip().isdigit():
			self._show_error("That looks like a barcode number. Please type what the item is.")
			return
		units_per_scan = self.units_box.value() if self.case_check.isChecked() else 1
		try:
			self.product = inv.register_product(
				self.conn, self.barcode, name, self.category_box.currentText(), units_per_scan
			)
		except InventoryError as error:
			self._show_error(str(error))
			return
		log.info("Registered %s as %r", self.product.barcode, self.product.name)
		self.accept()

	def _show_error(self, message: str) -> None:
		self.error_label.setText(message)
		self.error_label.show()

	@staticmethod
	def _set_note(label: QLabel, text: str, color: str) -> None:
		label.setText(text)
		label.setStyleSheet(f"color: {color};")