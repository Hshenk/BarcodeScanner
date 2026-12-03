"""Automatic daily backups, their status, and the Backups dialog."""

import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from foodbank import backup, db, paths
from foodbank.ui.common import RED, set_font

log = logging.getLogger(__name__)

EXTRA_FOLDER_KEY = "backup_extra_folder"
CHECK_INTERVAL_MS = 60 * 60 * 1000  # look once an hour for a missing daily backup
GRAY = "#555555"


class BackupKeeper(QObject):
	"""Makes the daily backup when one is due, and describes how backups are doing."""

	status_changed = Signal(str)

	def __init__(self, conn: sqlite3.Connection, folder: Path | None = None, parent: QObject | None = None) -> None:
		super().__init__(parent)
		self.conn = conn
		self.folder = folder or paths.backups_dir()
		self.problem: str | None = None
		self._timer = QTimer(self)
		self._timer.setInterval(CHECK_INTERVAL_MS)
		self._timer.timeout.connect(self.backup_if_needed)
		self._timer.start()

	# --- Settings ----------------------------------------------------------------------

	def extra_folder(self) -> Path | None:
		value = db.get_setting(self.conn, EXTRA_FOLDER_KEY)
		return Path(value) if value else None

	def set_extra_folder(self, folder: Path | None) -> None:
		db.set_setting(self.conn, EXTRA_FOLDER_KEY, str(folder) if folder else "")
		log.info("Extra backup folder set to %s", folder)
		self.status_changed.emit(self.status)

	# --- Backing up ----------------------------------------------------------------------

	def backup_if_needed(self) -> bool:
		"""Make today's backup if there isn't one yet. Returns True if a backup was made."""
		if backup.daily_backup_needed(self.folder, date.today()):
			return self.backup_now()
		return False

	def backup_now(self) -> bool:
		try:
			result = backup.make_daily_backup(self.conn, self.folder, self.extra_folder())
		except (OSError, sqlite3.Error, backup.BackupError) as error:
			self.problem = f"the backup failed ({error})"
			log.warning("Backup failed: %s", error)
		else:
			self.problem = f"the extra copy failed ({result.extra_error})" if result.extra_error else None
		self.status_changed.emit(self.status)
		return self.problem is None or self.problem.startswith("the extra copy")

	# --- Describing --------------------------------------------------------------------------

	@property
	def status(self) -> str:
		if self.problem:
			return f"Backup problem: {self.problem}"
		latest = backup.latest_backup(self.folder)
		if latest is None:
			return "No backups yet"
		when = backup.backup_time(latest)
		days = (date.today() - when.date()).days
		if days == 0:
			return f"Backed up today at {when:%H:%M}"
		if days == 1:
			return f"Last backup: yesterday at {when:%H:%M}"
		return f"Last backup: {when:%Y-%m-%d} ({days} days ago)"


class BackupDialog(QDialog):
	def __init__(self, keeper: BackupKeeper, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.keeper = keeper
		self.setWindowTitle("Backups")
		self.setMinimumWidth(640)
		set_font(self, 14)

		intro = QLabel(
			f"The program backs up the inventory automatically once a day and keeps the last "
			f"{backup.KEEP_DAILY} days of backups in:<br><b>{keeper.folder}</b><br><br>"
			"For protection if this computer is lost or breaks, also choose an <b>extra folder</b> "
			"somewhere else: a USB stick, or a OneDrive folder that is <i>not</i> shared with anyone."
		)
		intro.setWordWrap(True)
		self.extra_label = QLabel()
		self.extra_label.setWordWrap(True)
		self.count_label = QLabel()
		self.status_label = QLabel()
		self.status_label.setWordWrap(True)

		self.backup_button = QPushButton("Back up now")
		self.open_button = QPushButton("Open backups folder")
		self.extra_button = QPushButton("Choose extra folder…")
		self.no_extra_button = QPushButton("No extra copy")
		self.close_button = QPushButton("Close")
		for button in (self.backup_button, self.open_button, self.extra_button, self.no_extra_button, self.close_button):
			button.setMinimumHeight(44)
			button.setAutoDefault(False)
		self.backup_button.clicked.connect(lambda: self.keeper.backup_now())
		self.open_button.clicked.connect(self.open_folder)
		self.extra_button.clicked.connect(self.choose_extra_folder)
		self.no_extra_button.clicked.connect(lambda: self.keeper.set_extra_folder(None))
		self.close_button.clicked.connect(self.accept)

		top_buttons = QHBoxLayout()
		top_buttons.addWidget(self.backup_button)
		top_buttons.addWidget(self.open_button)
		top_buttons.addStretch()
		bottom_buttons = QHBoxLayout()
		bottom_buttons.addWidget(self.extra_button)
		bottom_buttons.addWidget(self.no_extra_button)
		bottom_buttons.addStretch()
		bottom_buttons.addWidget(self.close_button)

		layout = QVBoxLayout(self)
		layout.addWidget(intro)
		layout.addSpacing(8)
		layout.addWidget(self.count_label)
		layout.addWidget(self.status_label)
		layout.addLayout(top_buttons)
		layout.addSpacing(8)
		layout.addWidget(self.extra_label)
		layout.addLayout(bottom_buttons)

		self.keeper.status_changed.connect(self._refresh)
		self._refresh()

	def choose_extra_folder(self) -> None:
		folder = self._ask_folder()
		if folder is None:
			return
		self.keeper.set_extra_folder(folder)
		self.keeper.backup_now()  # make a copy there right away, so a problem shows up now

	def open_folder(self) -> None:
		QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.keeper.folder)))

	def _refresh(self) -> None:
		backups = backup.list_backups(self.keeper.folder)
		if backups:
			newest = backup.backup_time(backups[-1])
			self.count_label.setText(f"{len(backups)} backups here. Newest: {newest:%Y-%m-%d %H:%M}")
		else:
			self.count_label.setText("No backups yet.")
		status = self.keeper.status
		self.status_label.setText(status)
		self.status_label.setStyleSheet(f"color: {RED if status.startswith('Backup problem') else GRAY};")
		extra = self.keeper.extra_folder()
		self.extra_label.setText(f"Extra copy: <b>{extra}</b>" if extra else "Extra copy: <b>none</b>")
		self.no_extra_button.setEnabled(extra is not None)

	def _ask_folder(self) -> Path | None:
		chosen = QFileDialog.getExistingDirectory(self, "Choose a folder for extra backup copies", str(Path.home()))
		return Path(chosen) if chosen else None
