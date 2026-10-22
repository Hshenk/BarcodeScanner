"""The main application window."""

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMainWindow, QVBoxLayout, QWidget

from foodbank import APP_NAME, __version__, db, paths


class MainWindow(QMainWindow):
	def __init__(self, conn: sqlite3.Connection) -> None:
		super().__init__()
		self.conn = conn
		self.setWindowTitle(APP_NAME)
		self.resize(1000, 700)

		title = QLabel(APP_NAME)
		title.setAlignment(Qt.AlignmentFlag.AlignCenter)
		title_font = title.font()
		title_font.setPointSize(28)
		title_font.setBold(True)
		title.setFont(title_font)

		info = QLabel(
			f"Version {__version__}\n"
			f"Data folder: {paths.data_dir()}\n"
			f"Database schema version: {db.get_schema_version(self.conn)}"
		)
		info.setAlignment(Qt.AlignmentFlag.AlignCenter)
		info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

		layout = QVBoxLayout()
		layout.addStretch()
		layout.addWidget(title)
		layout.addWidget(info)
		layout.addStretch()

		central = QWidget()
		central.setLayout(layout)
		self.setCentralWidget(central)
