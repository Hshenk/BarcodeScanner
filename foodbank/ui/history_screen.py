"""The History tab: every entry, newest first, with filters, totals, and undo."""

import logging
import sqlite3
from datetime import date, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
	QAbstractItemView,
	QCheckBox,
	QComboBox,
	QHBoxLayout,
	QHeaderView,
	QLabel,
	QLineEdit,
	QMessageBox,
	QPushButton,
	QTableWidget,
	QTableWidgetItem,
	QVBoxLayout,
	QWidget,
)

from foodbank import inventory as inv
from foodbank.inventory import InventoryError, Transaction, TransactionFilter
from foodbank.ui.common import GREEN, RED, REASON_LABELS, set_font
from foodbank.ui.scan_screen import summarize

log = logging.getLogger(__name__)

# (label, how many days back from today; None = no limit)
PERIODS = [
	("Today", 0),
	("Last 7 days", 6),
	("Last 30 days", 29),
	("Last 12 months", 364),
	("All time", None),
]
DEFAULT_PERIOD = "Last 30 days"
MAX_ROWS = 500
COLUMNS = ["When", "Change", "Item", "Category", "Reason", "Note"]


class HistoryScreen(QWidget):
	# Emitted when this screen changes stock (an entry undone or brought back).
	stock_changed = Signal()

	def __init__(self, conn: sqlite3.Connection, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.transactions: list[Transaction] = []
		self.item_filter: tuple[int, str] | None = None  # (product id, name) when showing one item

		title = QLabel("History")
		set_font(title, 20, bold=True)

		self.period_box = QComboBox()
		for label, days in PERIODS:
			self.period_box.addItem(label, days)
		self.period_box.setCurrentText(DEFAULT_PERIOD)
		self.category_box = QComboBox()
		self.reason_box = QComboBox()
		self.reason_box.addItem("All reasons", None)
		for reason, label in REASON_LABELS.items():
			self.reason_box.addItem(label, reason)
		self.search_box = QLineEdit()
		self.search_box.setPlaceholderText("Search items, categories or notes…")
		self.search_box.setClearButtonEnabled(True)
		self.show_undone_check = QCheckBox("Show undone entries")
		self.show_undone_check.setChecked(True)
		for box in (self.period_box, self.category_box, self.reason_box):
			box.currentIndexChanged.connect(lambda: self.refresh())
		self.search_box.textChanged.connect(lambda: self.refresh())
		self.show_undone_check.toggled.connect(lambda: self.refresh())
		filters = QHBoxLayout()
		filters.addWidget(self.period_box)
		filters.addWidget(self.category_box)
		filters.addWidget(self.reason_box)
		filters.addWidget(self.search_box, stretch=1)
		filters.addWidget(self.show_undone_check)

		self.item_filter_label = QLabel()
		set_font(self.item_filter_label, 14, bold=True)
		self.clear_item_button = QPushButton("Show all items")
		self.clear_item_button.clicked.connect(self.clear_item_filter)
		self.item_filter_bar = QWidget()
		item_bar_layout = QHBoxLayout(self.item_filter_bar)
		item_bar_layout.setContentsMargins(0, 0, 0, 0)
		item_bar_layout.addWidget(self.item_filter_label)
		item_bar_layout.addStretch()
		item_bar_layout.addWidget(self.clear_item_button)
		self.item_filter_bar.hide()

		self.table = QTableWidget(0, len(COLUMNS))
		self.table.setHorizontalHeaderLabels(COLUMNS)
		self.table.verticalHeader().setVisible(False)
		self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
		self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
		self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
		set_font(self.table, 13)
		header = self.table.horizontalHeader()
		header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
		header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
		header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
		self.table.itemSelectionChanged.connect(self._update_buttons)

		self.undo_button = QPushButton("Undo this entry")
		self.undo_button.setMinimumHeight(48)
		set_font(self.undo_button, 14)
		self.undo_button.clicked.connect(self.toggle_undone)
		actions = QVBoxLayout()
		actions.addWidget(self.undo_button)
		actions.addStretch()

		middle = QHBoxLayout()
		middle.addWidget(self.table, stretch=1)
		middle.addSpacing(12)
		middle.addLayout(actions)

		self.summary_label = QLabel()
		set_font(self.summary_label, 13)
		self.status_label = QLabel()
		self.status_label.setWordWrap(True)
		set_font(self.status_label, 14)

		layout = QVBoxLayout(self)
		layout.setContentsMargins(24, 16, 24, 16)
		layout.addWidget(title)
		layout.addLayout(filters)
		layout.addWidget(self.item_filter_bar)
		layout.addLayout(middle, stretch=1)
		layout.addWidget(self.summary_label)
		layout.addWidget(self.status_label)

		self.refresh()

	# --- Filters ---------------------------------------------------------------------

	def current_filter(self) -> TransactionFilter:
		days = self.period_box.currentData()
		since = None if days is None else (date.today() - timedelta(days=days)).isoformat()
		return TransactionFilter(
			since=since,
			category_id=self.category_box.currentData(),
			reason=self.reason_box.currentData(),
			item_id=self.item_filter[0] if self.item_filter else None,
			search=self.search_box.text(),
			include_voided=self.show_undone_check.isChecked(),
		)

	def show_item(self, product_id: int, name: str) -> None:
		"""Show only one item's history (all time). Used by the Items tab's "Show history"."""
		self.item_filter = (product_id, name)
		self.item_filter_label.setText(f'Showing only "{name}" (and barcodes linked to it).')
		self.item_filter_bar.show()
		self.period_box.blockSignals(True)
		self.period_box.setCurrentText("All time")
		self.period_box.blockSignals(False)
		self.refresh()

	def clear_item_filter(self) -> None:
		self.item_filter = None
		self.item_filter_bar.hide()
		self.refresh()

	def _reload_categories(self) -> None:
		"""Refill the category filter (categories can be added or renamed), keeping the choice."""
		selected = self.category_box.currentData()
		self.category_box.blockSignals(True)
		self.category_box.clear()
		self.category_box.addItem("All categories", None)
		for category in inv.list_categories(self.conn, include_archived=True):
			label = f"{category.name} (archived)" if category.archived else category.name
			self.category_box.addItem(label, category.id)
		index = self.category_box.findData(selected)
		self.category_box.setCurrentIndex(index if index >= 0 else 0)
		self.category_box.blockSignals(False)

	# --- Loading and displaying -----------------------------------------------------

	def refresh(self, select_transaction_id: int | None = None) -> None:
		if select_transaction_id is None:
			select_transaction_id = self.selected_transaction_id()
		self._reload_categories()
		filters = self.current_filter()
		self.transactions = inv.list_transactions(self.conn, filters, limit=MAX_ROWS)
		summary = inv.summarize_transactions(self.conn, filters)

		self.table.setRowCount(len(self.transactions))
		for row, transaction in enumerate(self.transactions):
			reason = REASON_LABELS[transaction.reason]
			cells = [
				transaction.timestamp[:16],
				f"{transaction.quantity:+d}",
				transaction.product_name or "(count correction)",
				transaction.category_name,
				f"{reason} (undone)" if transaction.voided else reason,
				transaction.note or "",
			]
			for column, text in enumerate(cells):
				cell = QTableWidgetItem(text)
				if column == 1:
					cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
				if transaction.voided:
					font = cell.font()
					font.setStrikeOut(True)
					cell.setFont(font)
					cell.setForeground(QColor("gray"))
				elif column == 1:
					cell.setForeground(QColor(GREEN if transaction.quantity > 0 else RED))
				self.table.setItem(row, column, cell)
			self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, transaction.id)
			if transaction.id == select_transaction_id:
				self.table.selectRow(row)

		if summary.count > len(self.transactions):
			shown = f"Showing the newest {len(self.transactions)} of {summary.count:,} entries"
		else:
			shown = "1 entry" if summary.count == 1 else f"{summary.count:,} entries"
		self.summary_label.setText(
			f"{shown}   ·   Added: {summary.added:,}   ·   Removed: {summary.removed:,}"
			"   (undone entries aren't counted)"
		)
		self._update_buttons()

	def selected_transaction_id(self) -> int | None:
		rows = self.table.selectionModel().selectedRows()
		if not rows:
			return None
		return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

	def selected_transaction(self) -> Transaction | None:
		transaction_id = self.selected_transaction_id()
		return next((t for t in self.transactions if t.id == transaction_id), None)

	def _update_buttons(self) -> None:
		transaction = self.selected_transaction()
		self.undo_button.setEnabled(transaction is not None)
		voided = transaction is not None and transaction.voided
		self.undo_button.setText("Bring this entry back" if voided else "Undo this entry")

	def _show_status(self, message: str, color: str) -> None:
		self.status_label.setText(message)
		self.status_label.setStyleSheet(f"color: {color};")

	# --- Actions ---------------------------------------------------------------------

	def toggle_undone(self) -> None:
		transaction = self.selected_transaction()
		if transaction is None:
			return
		description = summarize(transaction)
		try:
			if transaction.voided:
				if not self._confirm("Bring this entry back?", f"Bring this entry back?\n\n{description}"):
					return
				inv.restore_transaction(self.conn, transaction.id)
				message = f"Brought back: {description}"
			else:
				if not self._confirm("Undo this entry?", f"Undo this entry?\n\n{description}"):
					return
				inv.void_transaction(self.conn, transaction.id)
				message = f"Undone: {description}"
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		log.info("%s", message)
		self._show_status(message, GREEN)
		self.refresh(select_transaction_id=transaction.id)
		self.stock_changed.emit()

	# --- Dialogs (small methods, so tests can replace them) ---------------------------

	def _confirm(self, title: str, text: str) -> bool:
		answer = QMessageBox.question(
			self,
			title,
			text,
			QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			QMessageBox.StandardButton.No,
		)
		return answer == QMessageBox.StandardButton.Yes
