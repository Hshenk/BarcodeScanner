"""The remote report: the stock report, saved automatically as a PDF into a folder that OneDrive
(or Google Drive) keeps in sync, so it can be checked from any device.

Nothing here talks to the internet. The program only writes a file; the sync app uploads it.
"""

import contextlib
import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from foodbank import db, reports
from foodbank.ui.common import RED, set_font
from foodbank.ui.printing import pdf_bytes
from foodbank.ui.report_documents import StockReportDocument

log = logging.getLogger(__name__)

FOLDER_KEY = "remote_report_folder"
FILE_NAME = "Food bank stock.pdf"
REFRESH_DELAY_MS = 3 * 60 * 1000  # the report is never more than this far behind
GRAY = "#555555"


class RemoteReporter(QObject):
	"""Keeps the remote report up to date. Every failure is reported in `status`, never raised."""

	status_changed = Signal(str)

	def __init__(self, conn: sqlite3.Connection, delay_ms: int = REFRESH_DELAY_MS, parent: QObject | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.status = "Off." if self.folder() is None else "Not updated yet since the program started."
		self._timer = QTimer(self)
		self._timer.setSingleShot(True)
		self._timer.setInterval(delay_ms)
		self._timer.timeout.connect(self.write_now)

	# --- Settings ----------------------------------------------------------------------

	def folder(self) -> Path | None:
		value = db.get_setting(self.conn, FOLDER_KEY)
		return Path(value) if value else None

	def set_folder(self, folder: Path | None) -> None:
		"""Choose the synced folder, or None to turn the remote report off."""
		db.set_setting(self.conn, FOLDER_KEY, str(folder) if folder else "")
		if folder is None:
			self._timer.stop()
			self._set_status("Off.")
			log.info("Remote report turned off")
		else:
			self._set_status("Folder chosen. Not updated yet.")
			log.info("Remote report folder set to %s", folder)

	# --- When to write ------------------------------------------------------------------

	@property
	def pending(self) -> bool:
		return self._timer.isActive()

	def schedule(self) -> None:
		"""Stock changed: write the report soon.

		The first change starts the timer, and later changes don't restart it, so even a busy day
		gets an update every few minutes.
		"""
		if self.folder() is not None and not self._timer.isActive():
			self._timer.start()

	def write_pending(self) -> None:
		"""Write right away if a write is waiting (used when the program closes)."""
		if self._timer.isActive():
			self.write_now()

	# --- Writing ------------------------------------------------------------------------

	def write_now(self) -> bool:
		"""Write the report now. Returns True if it worked."""
		self._timer.stop()
		folder = self.folder()
		if folder is None:
			self._set_status("Off.")
			return False
		stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
		if not folder.is_dir():
			return self._failed(stamp, f"the folder {folder} can't be found")

		target = folder / FILE_NAME
		temporary = folder / f"~{FILE_NAME}.writing"
		try:
			data = pdf_bytes(StockReportDocument(reports.stock_report_tables(self.conn), stamp))
			temporary.write_bytes(data)
			os.replace(temporary, target)  # one step: readers see the old file or the new one, never half
		except OSError as error:
			with contextlib.suppress(OSError):
				temporary.unlink(missing_ok=True)
			return self._failed(stamp, error.strerror or str(error))

		log.info("Wrote the remote report to %s", target)
		self._set_status(f"Updated {stamp}.")
		return True

	def _failed(self, stamp: str, reason: str) -> bool:
		log.warning("Couldn't write the remote report: %s", reason)
		self._set_status(f"Couldn't update at {stamp} ({reason}). It will try again after the next change.")
		return False

	def _set_status(self, text: str) -> None:
		self.status = text
		self.status_changed.emit(text)


class RemoteReportDialog(QDialog):
	"""Choose (or clear) the synced folder, and see whether the last update worked."""

	def __init__(self, reporter: RemoteReporter, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.reporter = reporter
		self.setWindowTitle("Remote report")
		self.setMinimumWidth(620)
		set_font(self, 14)

		intro = QLabel(
			"The program can keep a copy of the stock report in a folder that OneDrive or Google Drive "
			"syncs. The online backup of that folder can then be accessed by anyone signed into that OneDrive/Google Drive account, acting as a read-only copy of the stock. "
			"<br><br>"
			"This program only places a document in that folder. Cloud syncing needs to be set up through OneDrive of Google Drive."
			"<br><br>"
			"The report updates a few minutes after stock changes, and when the program closes."
		)
		intro.setWordWrap(True)
		self.folder_label = QLabel()
		self.folder_label.setWordWrap(True)
		self.status_label = QLabel()
		self.status_label.setWordWrap(True)

		self.choose_button = QPushButton("Choose folder…")
		self.off_button = QPushButton("Turn off")
		self.write_button = QPushButton("Update it now")
		self.close_button = QPushButton("Close")
		for button in (self.choose_button, self.off_button, self.write_button, self.close_button):
			button.setMinimumHeight(44)
			button.setAutoDefault(False)
		self.choose_button.clicked.connect(self.choose_folder)
		self.off_button.clicked.connect(self.turn_off)
		self.write_button.clicked.connect(lambda: self.reporter.write_now())
		self.close_button.clicked.connect(self.accept)
		buttons = QHBoxLayout()
		buttons.addWidget(self.choose_button)
		buttons.addWidget(self.off_button)
		buttons.addWidget(self.write_button)
		buttons.addStretch()
		buttons.addWidget(self.close_button)

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addSpacing(8)
		layout.addWidget(self.folder_label)
		layout.addWidget(self.status_label)
		layout.addSpacing(8)
		layout.addLayout(buttons)

		self.reporter.status_changed.connect(self._refresh)
		self._refresh()

	def choose_folder(self) -> None:
		folder = self._ask_folder()
		if folder is None:
			return
		self.reporter.set_folder(folder)
		self.reporter.write_now()  # write straight away, so a problem shows up now, not in 3 minutes

	def turn_off(self) -> None:
		self.reporter.set_folder(None)

	def _refresh(self) -> None:
		folder = self.reporter.folder()
		if folder is None:
			self.folder_label.setText("<b>Off.</b> No folder chosen.")
		else:
			self.folder_label.setText(f"Saving <b>{FILE_NAME}</b> in:<br>{folder}")
		failed = self.reporter.status.startswith("Couldn't")
		self.status_label.setText(self.reporter.status)
		self.status_label.setStyleSheet(f"color: {RED if failed else GRAY};")
		self.off_button.setEnabled(folder is not None)
		self.write_button.setEnabled(folder is not None)

	def _ask_folder(self) -> Path | None:
		chosen = QFileDialog.getExistingDirectory(self, "Choose the synced folder", str(Path.home()))
		return Path(chosen) if chosen else None
