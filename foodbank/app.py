"""Application startup."""

import logging
import sqlite3
import sys

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from foodbank import APP_NAME, __version__, backup, db, paths
from foodbank.logging_setup import setup_logging
from foodbank.ui.crash_dialog import install_crash_dialog
from foodbank.ui.main_window import MainWindow


log = logging.getLogger(__name__)

BASE_FONT_POINT_SIZE = 12

def claim_single_instance(path) -> QLockFile | None:
	"""Lock the data folder for this copy of the program. None means another copy already has it."""
	lock = QLockFile(str(path))
	lock.setStaleLockTime(0)  # the lock is held for hours, so never treat it as stale just because it's old
	return lock if lock.tryLock(100) else None


def main() -> int:
	setup_logging()
	log.info("Starting %s %s (data folder: %s)", APP_NAME, __version__, paths.data_dir())

	app = QApplication(sys.argv)
	install_crash_dialog()
	app.setApplicationName(APP_NAME)
	app.setApplicationVersion(__version__)
	app.setWindowIcon(QIcon(str(paths.resource_path("icon.ico"))))

	app.setStyle("Fusion")
	if hasattr(app.styleHints(), "setColorScheme"):
		app.styleHints().setColorScheme(Qt.ColorScheme.Light)

	font = app.font()
	font.setPointSize(BASE_FONT_POINT_SIZE)
	app.setFont(font)

	lock = claim_single_instance(paths.lock_path())
	if lock is None:
		log.info("Another copy is already running")
		QMessageBox.information(
			None,
			APP_NAME,
			f"{APP_NAME} is already open.\n\nLook for it on the taskbar at the bottom of the screen.",
		)
		return 0


	try:
		backup.backup_before_upgrade(paths.db_path(), paths.backups_dir())
		conn = db.open_database()
	except db.DatabaseTooNewError as error:
		log.error("%s", error)
		QMessageBox.critical(None, APP_NAME, str(error))
		return 1
	except (sqlite3.DatabaseError, backup.BackupError) as error:
		log.exception("The database couldn't be opened")
		QMessageBox.critical(
			None,
			APP_NAME,
			f"The inventory file couldn't be opened ({error}).\n\n"
			f"Nothing has been changed. Backups are in:\n{paths.backups_dir()}\n\n"
			"Please get help restoring a backup before using the program again.",
		)
		return 1

	log.info("Database ready (schema version %d)", db.get_schema_version(conn))

	window = MainWindow(conn)
	window.showMaximized()

	exit_code = app.exec()
	conn.close()
	lock.unlock()

	log.info("Exiting with code %s", exit_code)
	return exit_code