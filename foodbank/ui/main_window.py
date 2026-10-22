"""The main application window."""

import sqlite3

from PySide6.QtWidgets import QMainWindow

from foodbank import APP_NAME, __version__, paths
from foodbank.ui.scan_screen import ScanScreen


class MainWindow(QMainWindow):
	def __init__(self, conn: sqlite3.Connection) -> None:
		super().__init__()
		self.conn = conn
		self.setWindowTitle(APP_NAME)
		self.resize(1100, 800)

		self.scan_screen = ScanScreen(conn)
		self.setCentralWidget(self.scan_screen)
		self.statusBar().showMessage(f"Version {__version__}   ·   Data folder: {paths.data_dir()}")
