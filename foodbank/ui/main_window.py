"""The main application window: Scan and Stock tabs."""

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QTabWidget, QLabel, QPushButton

from foodbank import APP_NAME, __version__, paths
from foodbank.ui.scan_screen import ScanScreen
from foodbank.ui.stock_screen import StockScreen
from foodbank.ui.items_screen import ItemsScreen
from foodbank.ui.history_screen import HistoryScreen
from foodbank.ui.remote_report import RemoteReportDialog, RemoteReporter
from foodbank.ui.backups import BackupDialog, BackupKeeper
from foodbank.ui.common import RED



class MainWindow(QMainWindow):
	def __init__(self, conn: sqlite3.Connection) -> None:
		super().__init__()
		self.conn = conn
		self.setWindowTitle(APP_NAME)
		self.resize(1100, 800)

		self.scan_screen = ScanScreen(conn)
		self.stock_screen = StockScreen(conn)
		self.items_screen = ItemsScreen(conn)
		self.history_screen = HistoryScreen(conn)
		self.remote_report = RemoteReporter(conn, parent=self)
		self.backups = BackupKeeper(conn, parent=self)


		self.tabs = QTabWidget()
		self.tabs.setDocumentMode(True)
		self.tabs.addTab(self.scan_screen, "Scan")
		self.tabs.addTab(self.stock_screen, "Stock")
		self.tabs.addTab(self.items_screen, "Items")
		self.tabs.addTab(self.history_screen, "History")
		tab_bar = self.tabs.tabBar()
		tab_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Clicking a tab must not steal the scanner's focus.
		# Style sheets override fonts set with setFont(), so the font goes in the style sheet too.
		tab_bar.setStyleSheet("QTabBar::tab { padding: 10px 32px; font-size: 16pt; font-weight: bold; }")
		self.setCentralWidget(self.tabs)

		self.tabs.currentChanged.connect(self._tab_changed)
		self.scan_screen.stock_changed.connect(lambda: self.stock_screen.refresh())
		self.scan_screen.stock_changed.connect(lambda: self.items_screen.refresh())
		self.items_screen.stock_changed.connect(lambda: self.stock_screen.refresh())
		self.history_screen.stock_changed.connect(lambda: self.stock_screen.refresh())
		self.history_screen.stock_changed.connect(lambda: self.items_screen.refresh())
		self.items_screen.history_requested.connect(self._show_item_history)

		for screen in (self.scan_screen, self.stock_screen, self.items_screen, self.history_screen):
			screen.stock_changed.connect(lambda: self.remote_report.schedule())
		self.stock_screen.remote_report_requested.connect(self.open_remote_report)


		self.stock_screen.attention_count_changed.connect(self._show_attention_count)
		self.stock_screen.refresh()  # sets the Stock tab's label right away

		self.statusBar().showMessage(f"Version {__version__}   ·   Data folder: {paths.data_dir()}")
		self.remote_status = QLabel()
		self.statusBar().addPermanentWidget(self.remote_status)
		self.remote_report.status_changed.connect(self._show_remote_status)
		self._show_remote_status(self.remote_report.status)
		self.remote_report.schedule()  # refresh the report's "As of" time a few minutes after starting

		self.backup_button = QPushButton()
		self.backup_button.setFlat(True)
		self.backup_button.setToolTip("Backups")
		self.backup_button.clicked.connect(self.open_backups)
		self.statusBar().addPermanentWidget(self.backup_button)
		self.backups.status_changed.connect(self._show_backup_status)
		self._show_backup_status(self.backups.status)
		self.backups.backup_if_needed()  # the first time the program opens each day


	def _tab_changed(self, index: int) -> None:
		screen = self.tabs.widget(index)
		if screen is self.scan_screen:
			self.scan_screen.refresh_recent()  # counts may have been corrected on the Stock tab
			self.scan_screen.focus_scan_box()
		elif screen is self.stock_screen:
			self.stock_screen.refresh()
		elif screen is self.items_screen:
			self.items_screen.refresh()
		elif screen is self.history_screen:
			self.history_screen.refresh()

	def _show_item_history(self, product_id: int, name: str) -> None:
		self.history_screen.show_item(product_id, name)
		self.tabs.setCurrentWidget(self.history_screen)


	def _show_attention_count(self, count: int) -> None:
		label = f"Stock ({count} low)" if count else "Stock"
		self.tabs.setTabText(self.tabs.indexOf(self.stock_screen), label)

	def open_remote_report(self) -> None:
		RemoteReportDialog(self.remote_report, parent=self).exec()

	def _show_remote_status(self, status: str) -> None:
		self.remote_status.setText("" if self.remote_report.folder() is None else f"Remote report: {status}")

	def open_backups(self) -> None:
		BackupDialog(self.backups, parent=self).exec()

	def _show_backup_status(self, status: str) -> None:
		self.backup_button.setText(status)
		self.backup_button.setStyleSheet(f"color: {RED};" if status.startswith("Backup problem") else "")

	def closeEvent(self, event) -> None:
		self.remote_report.write_pending()  # don't lose the last few minutes of changes
		self.backups.backup_if_needed()  # e.g. if the program was opened before midnight
		super().closeEvent(event)

