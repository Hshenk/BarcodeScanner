"""The scan screen: where volunteers record food coming in and going out.

Design rules for this screen:
- The scan box must always have keyboard focus, because the scanner types into
  whatever has focus. Every other control is set to never take focus.
- The current mode (adding or removing) must be impossible to miss: the whole
  screen changes color.
- Every scan gets immediate, obvious feedback: a colored message and a sound.
"""

import logging
import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
	QAbstractItemView,
	QButtonGroup,
	QHBoxLayout,
	QHeaderView,
	QInputDialog,
	QLabel,
	QLineEdit,
	QMessageBox,
	QPushButton,
	QRadioButton,
	QTableWidget,
	QTableWidgetItem,
	QVBoxLayout,
	QWidget,
)

from foodbank import db
from foodbank import inventory as inv
from foodbank.inventory import InventoryError, Product, Reason, Transaction
from foodbank.ui import sounds
from foodbank.ui.new_item_dialog import NewItemDialog
from foodbank.ui.common import (
	BLUE,
	GREEN,
	LIGHT_GREEN,
	LIGHT_RED,
	ORANGE,
	RED,
	REASON_LABELS,
	no_focus,
	set_font,
)

log = logging.getLogger(__name__)

MAX_COUNT = 999
RECENT_ROWS = 15
#Scanners end each scan with Enter (Or sometimes Tab)
SUBMIT_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab)

class Mode(StrEnum):
	ADD = "add"
	REMOVE = "remove"

@dataclass(frozen=True)
class ModeLook:
	button_text: str
	banner: str
	accent: str
	background: str

MODE_LOOKS = {
	Mode.ADD: ModeLook("+  ADD ITEMS", "ADDING ITEMS: scan food coming in", GREEN, LIGHT_GREEN),
	Mode.REMOVE: ModeLook("−  REMOVE ITEMS", "REMOVING ITEMS: scan food going out", RED, LIGHT_RED),
}

# The reasons offered in each mode, in order. The first one is the default.
MODE_REASONS = {
	Mode.ADD: [Reason.DONATION, Reason.MISC],
	Mode.REMOVE: [Reason.DISTRIBUTED, Reason.DISCARDED, Reason.MISC],
}

# Radio button text: a little more explanation than the short REASON_LABELS.
REASON_CHOICE_TEXT = {
	Reason.DONATION: "Donation",
	Reason.DISTRIBUTED: "Given out",
	Reason.DISCARDED: "Thrown out (expired or damaged)",
	Reason.MISC: "Other (you'll add a note)",
}

FEEDBACK_COLORS = {"info": BLUE, "success": GREEN, "warning": ORANGE, "error": RED}


class ScanBox(QLineEdit):
	"""The text box the scanner types into.

	Enter (or Tab) submits the text. Focus changes are reported so the screen
	can show whether it's ready to scan.
	"""

	submitted = Signal(str)
	focus_changed = Signal(bool)

	def event(self, event: QEvent) -> bool:
		# Handled in event() rather than keyPressEvent() because Qt uses Tab to
		# move focus before keyPressEvent() would ever see it.
		if event.type() == QEvent.Type.KeyPress and event.key() in SUBMIT_KEYS:
			text = self.text()
			self.clear()
			self.submitted.emit(text)
			return True
		return super().event(event)

	def focusInEvent(self, event) -> None:
		super().focusInEvent(event)
		self.focus_changed.emit(True)

	def focusOutEvent(self, event) -> None:
		super().focusOutEvent(event)
		self.focus_changed.emit(False)


class ScanScreen(QWidget):
	# Emitted whenever this screen changes stock (a scan is recorded or undone).
	stock_changed = Signal()

	def __init__(self, conn: sqlite3.Connection, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.mode = Mode.ADD
		self.count = 1
		self.last_transaction_id: int | None = None
		self.last_category_id: int | None = None
		self.feedback_kind = "info"

		# Lets the style sheet paint this widget's background (a plain QWidget
		# normally ignores background colors in style sheets).
		self.setObjectName("scanScreen")
		self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

		layout = QVBoxLayout(self)
		layout.setContentsMargins(24, 16, 24, 16)
		layout.setSpacing(14)
		layout.addLayout(self._build_mode_buttons())
		layout.addWidget(self._build_banner())
		layout.addWidget(self._build_reason_rows())
		layout.addLayout(self._build_amount_row())
		layout.addLayout(self._build_scan_row())
		layout.addLayout(self._build_feedback_row())
		layout.addWidget(self._build_recent_entries(), stretch=1)

		# Nothing on this screen may take keyboard focus except the scan box.
		no_focus(*self.findChildren(QWidget))
		self.scan_box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

		self.set_mode(Mode.ADD)
		self.refresh_recent()
		self._show_ready_state(False)
		self.show_feedback("Ready. Scan an item to begin.", "info")

	# --- Building the screen ------------------------------------------------------

	def _build_mode_buttons(self) -> QHBoxLayout:
		row = QHBoxLayout()
		self.mode_buttons: dict[Mode, QPushButton] = {}
		for mode, look in MODE_LOOKS.items():
			button = QPushButton(look.button_text)
			button.setMinimumHeight(70)
			set_font(button, 20, bold=True)
			# m=mode freezes the current value; see the notes below.
			button.clicked.connect(lambda checked=False, m=mode: self.set_mode(m))
			self.mode_buttons[mode] = button
			row.addWidget(button)
		return row

	def _build_banner(self) -> QLabel:
		self.banner = QLabel()
		self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
		set_font(self.banner, 22, bold=True)
		return self.banner

	def _build_reason_rows(self) -> QWidget:
		"""One row of reason choices per mode; only the current mode's row is shown."""
		container = QWidget()
		layout = QVBoxLayout(container)
		layout.setContentsMargins(0, 0, 0, 0)
		self.reason_groups: dict[Mode, QButtonGroup] = {}
		self.reason_rows: dict[Mode, QWidget] = {}

		for mode, reasons in MODE_REASONS.items():
			row = QWidget()
			row_layout = QHBoxLayout(row)
			row_layout.setContentsMargins(0, 0, 0, 0)
			label = QLabel("Reason:")
			set_font(label, 16, bold=True)
			row_layout.addWidget(label)

			group = QButtonGroup(self)
			for index, reason in enumerate(reasons):
				radio = QRadioButton(REASON_CHOICE_TEXT[reason])
				set_font(radio, 16)
				group.addButton(radio, index)
				row_layout.addWidget(radio)
			row_layout.addStretch()

			self.reason_groups[mode] = group
			self.reason_rows[mode] = row
			layout.addWidget(row)
		return container

	def _build_amount_row(self) -> QHBoxLayout:
		label = QLabel("How many:")
		set_font(label, 16, bold=True)

		self.minus_button = QPushButton("−")
		self.plus_button = QPushButton("+")
		for button in (self.minus_button, self.plus_button):
			button.setFixedSize(56, 56)
			set_font(button, 22, bold=True)
		self.minus_button.clicked.connect(lambda: self.set_count(self.count - 1))
		self.plus_button.clicked.connect(lambda: self.set_count(self.count + 1))

		self.count_label = QLabel()
		self.count_label.setMinimumWidth(80)
		self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
		set_font(self.count_label, 26, bold=True)

		self.type_amount_button = QPushButton("Type amount…")
		self.type_amount_button.setMinimumHeight(56)
		set_font(self.type_amount_button, 16)
		self.type_amount_button.clicked.connect(self._type_amount)

		hint = QLabel("Set this before scanning. It goes back to 1 after each scan.")
		hint.setStyleSheet("color: #555;")

		row = QHBoxLayout()
		row.addWidget(label)
		row.addWidget(self.minus_button)
		row.addWidget(self.count_label)
		row.addWidget(self.plus_button)
		row.addSpacing(12)
		row.addWidget(self.type_amount_button)
		row.addSpacing(12)
		row.addWidget(hint)
		row.addStretch()
		return row

	def _build_scan_row(self) -> QVBoxLayout:
		label = QLabel("Scan or type a barcode:")
		set_font(label, 16, bold=True)

		self.scan_box = ScanBox()
		self.scan_box.setMinimumHeight(56)
		self.scan_box.setPlaceholderText("Scan an item…")
		set_font(self.scan_box, 20)
		self.scan_box.submitted.connect(self.process_scan)
		self.scan_box.focus_changed.connect(self._show_ready_state)

		self.ready_label = QLabel()
		set_font(self.ready_label, 14, bold=True)

		box_row = QHBoxLayout()
		box_row.addWidget(self.scan_box, stretch=1)
		box_row.addSpacing(12)
		box_row.addWidget(self.ready_label)

		column = QVBoxLayout()
		column.addWidget(label)
		column.addLayout(box_row)
		return column

	def _build_feedback_row(self) -> QHBoxLayout:
		self.feedback_label = QLabel()
		self.feedback_label.setWordWrap(True)
		self.feedback_label.setMinimumHeight(110)
		set_font(self.feedback_label, 18)

		self.undo_button = QPushButton("Undo last scan")
		self.undo_button.setMinimumHeight(56)
		set_font(self.undo_button, 16)
		self.undo_button.clicked.connect(self.undo_last)

		row = QHBoxLayout()
		row.addWidget(self.feedback_label, stretch=1)
		row.addWidget(self.undo_button, alignment=Qt.AlignmentFlag.AlignTop)
		return row

	def _build_recent_entries(self) -> QWidget:
		title = QLabel("Recent entries")
		set_font(title, 14, bold=True)

		self.recent_table = QTableWidget(0, 5)
		self.recent_table.setHorizontalHeaderLabels(["Time", "Change", "Item", "Category", "Reason"])
		self.recent_table.verticalHeader().setVisible(False)
		self.recent_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
		self.recent_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
		header = self.recent_table.horizontalHeader()
		header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
		header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

		container = QWidget()
		layout = QVBoxLayout(container)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.addWidget(title)
		layout.addWidget(self.recent_table)
		return container

	# --- Actions --------------------------------------------------------------------

	def set_mode(self, mode: Mode) -> None:
		self.mode = mode
		look = MODE_LOOKS[mode]
		self.setStyleSheet(f"#scanScreen {{ background-color: {look.background}; }}")
		self.banner.setText(look.banner)
		self.banner.setStyleSheet(f"color: {look.accent};")
		for button_mode, button in self.mode_buttons.items():
			button.setStyleSheet(_mode_button_style(MODE_LOOKS[button_mode].accent, button_mode is mode))
		for row_mode, row in self.reason_rows.items():
			row.setVisible(row_mode is mode)
		self.set_reason(MODE_REASONS[mode][0])
		self.set_count(1)
		self.focus_scan_box()

	def set_reason(self, reason: Reason) -> None:
		index = MODE_REASONS[self.mode].index(reason)
		self.reason_groups[self.mode].button(index).setChecked(True)

	def current_reason(self) -> Reason:
		return MODE_REASONS[self.mode][self.reason_groups[self.mode].checkedId()]

	def set_count(self, count: int) -> None:
		self.count = max(1, min(MAX_COUNT, count))
		self.count_label.setText(str(self.count))
		self.minus_button.setEnabled(self.count > 1)

	def process_scan(self, text: str) -> None:
		"""Handle one scanned (or typed) barcode."""
		if not text.strip():
			return  # An Enter with nothing typed; ignore it quietly.
		try:
			product = inv.find_product_by_barcode(self.conn, text)
		except InventoryError as error:
			self.show_feedback(str(error), "error")
			return
		if product is None:
			self._handle_unknown_barcode(text.strip())
			return
		self._record(product)

	def _record(self, product: Product, intro: str = "") -> None:
		reason = self.current_reason()
		count = self.count
		note = None
		if reason == Reason.MISC:
			note = self._ask_for_note()
			self.focus_scan_box()
			if note is None:
				self.show_feedback('Nothing was recorded. "Other" entries need a note.', "warning")
				return

		try:
			if self.mode is Mode.ADD:
				transaction = inv.add_stock(self.conn, product.id, count, reason, note)
			else:
				transaction = inv.remove_stock(self.conn, product.id, count, reason, note)
		except InventoryError as error:
			self.show_feedback(str(error), "error")
			return

		log.info("Recorded %+d of %r (%s)", transaction.quantity, product.name, reason)
		self.last_transaction_id = transaction.id
		self.last_category_id = product.category_id
		self.set_count(1)
		self.refresh_recent()
		self.stock_changed.emit()

		verb = "Added" if self.mode is Mode.ADD else "Removed"
		message = f"{intro}{verb} {count} × {product.name}"
		if product.units_per_scan > 1:
			message += f" = {abs(transaction.quantity)} items"
		stock = inv.get_stock(self.conn, product.category_id)
		item = inv.get_product(self.conn, product.item_id)
		item_stock = inv.get_item_stock(self.conn, item.id)
		message += f"\n{transaction.category_name}: {stock} in stock   ·   {item.name}: {item_stock}"
		
		if stock < 0:
			message += "\nThat's below zero, so some items were probably never scanned in. A shelf count will fix it."
			self.show_feedback(message, "warning")
		else:
			self.show_feedback(message, "success")

	def _handle_unknown_barcode(self, code: str) -> None:
		sounds.play("warning")  # A dialog is about to appear; get their attention.
		product = self._register_new_item(code)
		self.focus_scan_box()
		if product is None:
			self.show_feedback(f"Nothing was recorded. The barcode {code} still isn't registered.", "warning")
			return
		self._record(product, intro="New item saved. ")

	def undo_last(self) -> None:
		if self.last_transaction_id is None:
			return
		transaction = inv.get_transaction(self.conn, self.last_transaction_id)
		confirmed = self._confirm("Undo last scan?", f"Undo this entry?\n\n{summarize(transaction)}")
		self.focus_scan_box()
		if not confirmed:
			return
		try:
			inv.void_transaction(self.conn, transaction.id)
		except InventoryError as error:
			self.show_feedback(str(error), "error")
			return

		log.info("Undid transaction %d", transaction.id)
		self.last_transaction_id = None
		self.refresh_recent()
		self.stock_changed.emit()
		stock = inv.get_stock(self.conn, transaction.category_id)
		self.show_feedback(f"Undone: {summarize(transaction)}\n{transaction.category_name}: {stock} in stock", "info")

	def _type_amount(self) -> None:
		amount = self._ask_for_amount()
		if amount is not None:
			self.set_count(amount)
		self.focus_scan_box()

	# --- Dialogs (small methods, so tests can replace them) ---------------------------

	def _ask_for_note(self) -> str | None:
		text, ok = QInputDialog.getText(self, "Add a note", 'What is this "Other" entry for?')
		return text.strip() if ok and text.strip() else None

	def _register_new_item(self, code: str) -> Product | None:
		verb = "add" if self.mode is Mode.ADD else "remove"
		dialog = NewItemDialog(
			self.conn,
			code,
			save_text=f"Save and {verb} it",
			default_category_id=self.last_category_id,
			parent=self,
		)
		dialog.exec()
		return dialog.product

	def _ask_for_amount(self) -> int | None:
		value, ok = QInputDialog.getInt(self, "How many?", "How many of the next item?", self.count, 1, MAX_COUNT)
		return value if ok else None

	def _confirm(self, title: str, text: str) -> bool:
		# Default is No: if someone scans while this is open, the scanner's Enter answers "No".
		answer = QMessageBox.question(
			self,
			title,
			text,
			QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			QMessageBox.StandardButton.No,
		)
		return answer == QMessageBox.StandardButton.Yes

	def focus_scan_box(self) -> None:
		"""Put the cursor back in the scan box, making sure our window is the active one."""
		self.window().activateWindow()
		self.scan_box.setFocus()

	# --- Display ----------------------------------------------------------------------

	def show_feedback(self, message: str, kind: str) -> None:
		"""Show a message. `kind` ("info", "success", "warning", "error") sets the color and sound."""
		self.feedback_kind = kind
		color = FEEDBACK_COLORS[kind]
		self.feedback_label.setText(message)
		self.feedback_label.setStyleSheet(
			f"QLabel {{ background-color: white; color: {color}; border: 3px solid {color};"
			f" border-radius: 8px; padding: 12px; }}"
		)
		sounds.play(kind)

	def refresh_recent(self) -> None:
		transactions = inv.list_recent_transactions(self.conn, RECENT_ROWS)
		today = db.now()[:10]
		self.recent_table.setRowCount(len(transactions))
		for row, transaction in enumerate(transactions):
			# Today's entries show just the time; older ones also show the month and day.
			when = transaction.timestamp[11:16] if transaction.timestamp[:10] == today else transaction.timestamp[5:16]
			reason = REASON_LABELS[transaction.reason]
			cells = [
				when,
				f"{transaction.quantity:+d}",
				transaction.product_name or "(count correction)",
				transaction.category_name,
				f"{reason} (undone)" if transaction.voided else reason,
			]
			for column, text in enumerate(cells):
				item = QTableWidgetItem(text)
				if transaction.voided:
					font = item.font()
					font.setStrikeOut(True)
					item.setFont(font)
					item.setForeground(QColor("gray"))
				elif column == 1:
					item.setForeground(QColor(GREEN if transaction.quantity > 0 else RED))
				self.recent_table.setItem(row, column, item)
		self.undo_button.setEnabled(self.last_transaction_id is not None)

	def _show_ready_state(self, has_focus: bool) -> None:
		if has_focus:
			self.ready_label.setText("●  Ready to scan")
			self.ready_label.setStyleSheet(f"color: {GREEN};")
		else:
			self.ready_label.setText("●  NOT READY: click here before scanning")
			self.ready_label.setStyleSheet(f"color: {RED};")

	# --- Qt event handlers ---------------------------------------------------------------

	def showEvent(self, event) -> None:
		super().showEvent(event)
		self.focus_scan_box()

	def mousePressEvent(self, event) -> None:
		# Clicking anywhere on the screen puts the cursor back in the scan box.
		self.focus_scan_box()
		super().mousePressEvent(event)


def summarize(transaction: Transaction) -> str:
	"""A short description of an entry, e.g. "+24  Corn 15oz (case)  (Donation)"."""
	item = transaction.product_name or transaction.category_name
	return f"{transaction.quantity:+d}  {item}  ({REASON_LABELS[transaction.reason]})"


def _mode_button_style(accent: str, active: bool) -> str:
	if active:
		return f"QPushButton {{ background-color: {accent}; color: white; border: none; border-radius: 8px; }}"
	return (
		f"QPushButton {{ background-color: white; color: {accent}; border: 2px solid {accent};"
		f" border-radius: 8px; }}"
	)