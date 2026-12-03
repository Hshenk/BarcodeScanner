"""The stock screen: current counts for every category, plus category management."""

import logging
import sqlite3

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
	QMessageBox,
	QPushButton,
	QTableWidget,
	QTableWidgetItem,
	QVBoxLayout,
	QWidget,
	QDialog,
	QFileDialog,
)
from datetime import date, datetime
from pathlib import Path

from foodbank import inventory as inv
from foodbank import reports, stats
from foodbank.reports import needs_attention, status_text
from foodbank.inventory import InventoryError, StockLevel
from foodbank.ui.common import GREEN, ORANGE, RED, set_font
from foodbank.ui.printing import Document, print_with_preview
from foodbank.ui.report_documents import (
	MenuDocument,
	MenuOptionsDialog,
	PeriodReportDocument,
	ReportChoice,
	ReportChoiceDialog,
	StockReportDocument,
)


log = logging.getLogger(__name__)

MAX_COUNT = 99_999
LIGHT_ORANGE = "#fff1e0"
COLUMNS = ["Category", "In stock", "Warn at", "Status", "Lasts about"]


class StockScreen(QWidget):
	# Emitted after every refresh with the number of categories needing attention.
	attention_count_changed = Signal(int)
	# Emitted after a change made on this screen (warning level, count, rename, merge, archive).
	stock_changed = Signal()
	# Emitted to ask the main window to open the remote report settings.
	remote_report_requested = Signal()


	def __init__(self, conn: sqlite3.Connection, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.levels: list[StockLevel] = []

		title = QLabel("Current stock")
		set_font(title, 20, bold=True)
		self.summary_label = QLabel()
		set_font(self.summary_label, 14, bold=True)
		header = QHBoxLayout()
		header.addWidget(title)
		header.addStretch()
		header.addWidget(self.summary_label)

		self.search_box = QLineEdit()
		self.search_box.setPlaceholderText("Find a category…")
		self.search_box.setClearButtonEnabled(True)
		set_font(self.search_box, 14)
		self.search_box.textChanged.connect(lambda: self._fill_table(self.selected_category_id()))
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
		self.table.itemDoubleClicked.connect(lambda item: self.set_warning_level())

		self.threshold_button = QPushButton("Set warning level…")
		self.count_button = QPushButton("Correct the count…")
		self.rename_button = QPushButton("Rename…")
		self.merge_button = QPushButton("Merge into another…")
		self.archive_button = QPushButton("Archive")
		self.threshold_button.clicked.connect(self.set_warning_level)
		self.count_button.clicked.connect(self.correct_count)
		self.rename_button.clicked.connect(self.rename)
		self.merge_button.clicked.connect(self.merge)
		self.archive_button.clicked.connect(self.toggle_archived)
		self.menu_button = QPushButton("Print customer menu…")
		self.report_button = QPushButton("Print report…")
		self.export_button = QPushButton("Export to Excel…")
		self.menu_button.clicked.connect(self.print_menu)
		self.report_button.clicked.connect(self.print_report)
		self.export_button.clicked.connect(self.export_excel)
		self.remote_button = QPushButton("Remote report…")
		self.remote_button.clicked.connect(self.remote_report_requested)
		printouts = QLabel("Printouts")
		set_font(printouts, 12, bold=True)

		actions = QVBoxLayout()
		for button in self._action_buttons():
			button.setMinimumHeight(48)
			set_font(button, 14)
			actions.addWidget(button)
		actions.addSpacing(16)
		actions.addWidget(printouts)
		for button in (self.menu_button, self.report_button, self.export_button, self.remote_button):
			button.setMinimumHeight(48)
			set_font(button, 14)
			actions.addWidget(button)
		help_text = QLabel(
			"Warning level: when the count drops to this number or lower, the category "
			"is marked as running low. 0 means never warn."
		)
		help_text.setWordWrap(True)
		help_text.setStyleSheet("color: #555;")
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

	def _action_buttons(self) -> list[QPushButton]:
		return [self.threshold_button, self.count_button, self.rename_button, self.merge_button, self.archive_button]

	# --- Loading and displaying -----------------------------------------------------

	def refresh(self, select_category_id: int | None = None) -> None:
		"""Reload counts from the database. Keeps the current selection unless told otherwise."""
		if select_category_id is None:
			select_category_id = self.selected_category_id()
		levels = inv.list_stock_levels(self.conn, include_archived=self.show_archived_check.isChecked())
		self.days_left = stats.days_left_by_category(self.conn, levels, date.today())

		def sort_key(level: StockLevel) -> tuple:
			# Problems first, archived last, alphabetical within each group.
			attention = needs_attention(level, self.days_left[level.category_id])
			return (not attention, level.archived, level.name.casefold())

		self.levels = sorted(levels, key=sort_key)

		attention = sum(1 for level in self.levels if needs_attention(level, self.days_left[level.category_id]))

		if attention:
			noun = "category needs" if attention == 1 else "categories need"
			self.summary_label.setText(f"{attention} {noun} attention")
			self.summary_label.setStyleSheet(f"color: {ORANGE};")
		else:
			self.summary_label.setText("Nothing is running low")
			self.summary_label.setStyleSheet(f"color: {GREEN};")

		self._fill_table(select_category_id)
		self.attention_count_changed.emit(attention)

	def _fill_table(self, select_category_id: int | None) -> None:
		search = self.search_box.text().strip().casefold()
		shown = [level for level in self.levels if search in level.name.casefold()]

		self.table.setRowCount(len(shown))
		for row, level in enumerate(shown):
			days = self.days_left[level.category_id]
			cells = [
				level.name,
				str(level.quantity),
				str(level.low_stock_threshold) if level.low_stock_threshold else "—",
				status_text(level, days),
				stats.describe_days_left(days),
			]
			for column, text in enumerate(cells):
				item = QTableWidgetItem(text)
				if column in (1, 2):
					item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
				if needs_attention(level, days):
					item.setBackground(QColor(LIGHT_ORANGE))
				if level.archived:
					item.setForeground(QColor("gray"))
				elif level.quantity < 0 and column in (1, 3):
					item.setForeground(QColor(RED))
				self.table.setItem(row, column, item)
			# Remember which category each row is, so the selection survives sorting and filtering.
			self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, level.category_id)

		self.table.clearSelection()
		for row, level in enumerate(shown):
			if level.category_id == select_category_id:
				self.table.selectRow(row)
		self._update_buttons()

	def selected_category_id(self) -> int | None:
		rows = self.table.selectionModel().selectedRows()
		if not rows:
			return None
		return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

	def selected_level(self) -> StockLevel | None:
		category_id = self.selected_category_id()
		return next((level for level in self.levels if level.category_id == category_id), None)

	def _update_buttons(self) -> None:
		level = self.selected_level()
		for button in self._action_buttons():
			button.setEnabled(level is not None)
		self.archive_button.setText("Restore" if level is not None and level.archived else "Archive")

	def _show_status(self, message: str, color: str) -> None:
		self.status_label.setText(message)
		self.status_label.setStyleSheet(f"color: {color};")

	def _done(self, message: str, category_id: int) -> None:
		"""After a successful change: report it, reload, and keep the category selected."""
		log.info("%s", message)
		self._show_status(message, GREEN)
		self.refresh(select_category_id=category_id)
		self.stock_changed.emit()

	# --- Actions ---------------------------------------------------------------------

	def set_warning_level(self) -> None:
		level = self.selected_level()
		if level is None:
			return
		value = self._ask_int(
			"Warning level",
			f'Mark "{level.name}" as running low when the count is at or below:\n(0 = never warn)',
			level.low_stock_threshold,
			0,
			MAX_COUNT,
		)
		if value is None:
			return
		try:
			inv.set_low_stock_threshold(self.conn, level.category_id, value)
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		if value:
			self._done(f'"{level.name}" will now show as running low at {value} or fewer.', level.category_id)
		else:
			self._done(f'"{level.name}" will never show as running low.', level.category_id)

	def correct_count(self) -> None:
		level = self.selected_level()
		if level is None:
			return
		value = self._ask_int(
			"Correct the count",
			f'How many "{level.name}" are actually on the shelf right now?',
			max(level.quantity, 0),
			0,
			MAX_COUNT,
		)
		if value is None:
			return
		try:
			change = inv.adjust_to_count(self.conn, level.category_id, value, note="Shelf count")
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		if change is None:
			self._done(f'The count for "{level.name}" was already {value}. Nothing changed.', level.category_id)
		else:
			self._done(f'Count for "{level.name}" changed from {level.quantity} to {value}.', level.category_id)

	def rename(self) -> None:
		level = self.selected_level()
		if level is None:
			return
		new_name = self._ask_text("Rename category", f'New name for "{level.name}":', level.name)
		if new_name is None:
			return
		try:
			category = inv.rename_category(self.conn, level.category_id, new_name)
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		self._done(f'Renamed "{level.name}" to "{category.name}".', category.id)

	def merge(self) -> None:
		level = self.selected_level()
		if level is None:
			return
		others = [other for other in inv.list_stock_levels(self.conn) if other.category_id != level.category_id]
		if not others:
			self._show_status("There's no other category to merge into.", RED)
			return
		names = [other.name for other in others]
		choice = self._ask_choice(
			"Merge categories",
			f'Merge "{level.name}" into which category?',
			names,
		)
		if choice is None:
			return
		target = others[names.index(choice)]
		confirmed = self._confirm(
			"Merge categories?",
			f'Move everything from "{level.name}" ({level.quantity} in stock) into '
			f'"{target.name}" ({target.quantity} in stock)?\n\n'
			f'Its items and history will move to "{target.name}", and "{level.name}" '
			"will be removed. This can't be undone.",
		)
		if not confirmed:
			return
		try:
			merged = inv.merge_categories(self.conn, level.category_id, target.category_id)
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		total = inv.get_stock(self.conn, merged.id)
		self._done(f'Merged "{level.name}" into "{merged.name}", which now has {total} in stock.', merged.id)

	def toggle_archived(self) -> None:
		level = self.selected_level()
		if level is None:
			return
		try:
			if level.archived:
				inv.restore_category(self.conn, level.category_id)
				message = f'Restored "{level.name}".'
			else:
				confirmed = self._confirm(
					"Archive category?",
					f'Archive "{level.name}"?\n\nIt will be hidden from the stock list and the new-item '
					"dialog. If one of its items is scanned later, it comes back automatically.",
				)
				if not confirmed:
					return
				inv.archive_category(self.conn, level.category_id)
				message = f'Archived "{level.name}". Tick "Show archived categories" to see it again.'
		except InventoryError as error:
			self._show_status(str(error), RED)
			return
		self._done(message, level.category_id)

	# --- Printouts -------------------------------------------------------------------

	def print_menu(self) -> None:
		options = self._ask_menu_options(*reports.get_menu_options(self.conn))
		if options is None:
			return
		by_items, show_limited = options
		reports.save_menu_options(self.conn, by_items, show_limited)
		self._preview(MenuDocument(reports.menu_lines(self.conn, by_items, show_limited), date.today()))

	def print_report(self) -> None:
		choice = self._ask_report_choice()
		if choice is None:
			return
		today = date.today()
		if choice.kind == "stock":
			as_of = datetime.now().strftime("%Y-%m-%d %H:%M")
			self._preview(StockReportDocument(reports.stock_report_tables(self.conn, today), as_of))
			return
		if choice.kind == "month":
			report = stats.month_report(self.conn, choice.year, choice.month, today)
		else:
			report = stats.year_report(self.conn, choice.year, today)
		self._preview(PeriodReportDocument(report))

	def export_excel(self) -> None:
		suggested = Path.home() / "Documents" / f"Food bank stock {date.today().isoformat()}.csv"
		path = self._ask_save_path(suggested)
		if path is None:
			return
		try:
			rows = reports.export_stock_csv(self.conn, path)
		except OSError as error:
			self._show_status(
				f"Couldn't save the file ({error.strerror or error}). "
				"If it's open in Excel, close it there and try again.",
				RED,
			)
			return
		log.info("Exported %d rows to %s", rows, path)
		self._show_status(f"Saved {rows} rows to {path}. Double-click the file to open it in Excel.", GREEN)

	# --- Dialogs (small methods, so tests can replace them) ---------------------------

	def _ask_int(self, title: str, label: str, value: int, minimum: int, maximum: int) -> int | None:
		number, ok = QInputDialog.getInt(self, title, label, value, minimum, maximum)
		return number if ok else None

	def _ask_text(self, title: str, label: str, text: str) -> str | None:
		answer, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, text)
		return answer if ok else None

	def _ask_choice(self, title: str, label: str, choices: list[str]) -> str | None:
		answer, ok = QInputDialog.getItem(self, title, label, choices, 0, False)
		return answer if ok else None

	def _confirm(self, title: str, text: str) -> bool:
		answer = QMessageBox.question(
			self,
			title,
			text,
			QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			QMessageBox.StandardButton.No,
		)
		return answer == QMessageBox.StandardButton.Yes

	def _ask_menu_options(self, by_items: bool, show_limited: bool) -> tuple[bool, bool] | None:
		dialog = MenuOptionsDialog(by_items, show_limited, parent=self)
		if dialog.exec() != QDialog.DialogCode.Accepted.value:
			return None
		return dialog.options()
	
	def _ask_report_choice(self) -> ReportChoice | None:
		dialog = ReportChoiceDialog(date.today(), parent=self)
		if dialog.exec() != QDialog.DialogCode.Accepted.value:
			return None
		return dialog.choice()

	def _ask_save_path(self, suggested: Path) -> Path | None:
		path, _ = QFileDialog.getSaveFileName(self, "Export stock for Excel", str(suggested), "CSV files (*.csv)")
		return Path(path) if path else None

	def _preview(self, document: Document) -> None:
		print_with_preview(self, document)
