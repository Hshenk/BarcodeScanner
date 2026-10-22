"""Application startup."""

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from foodbank import APP_NAME, __version__, db, paths
from foodbank.logging_setup import setup_logging
from foodbank.ui.main_window import MainWindow

log = logging.getLogger(__name__)

BASE_FONT_POINT_SIZE = 12

def main() -> int:
	setup_logging()
	log.info("Starting %s %s (data folder: %s)", APP_NAME, __version__, paths.data_dir())

	app = QApplication(sys.argv)
	app.setApplicationName(APP_NAME)
	app.setApplicationVersion(__version__)

	app.setStyle("Fusion")
	if hasattr(app.styleHints(), "setColorScheme"):
		app.styleHints().setColorScheme(Qt.ColorScheme.Light)

	font = app.font()
	font.setPointSize(BASE_FONT_POINT_SIZE)
	app.setFont(font)

	try:
		conn = db.open_database()
	except db.DatabaseTooNewError as error:
		log.error("%s", error)
		QMessageBox.critical(None, APP_NAME, str(error))
		return 1
	log.info("Database ready (schema version %d)", db.get_schema_version(conn))

	window = MainWindow(conn)
	window.showMaximized()

	exit_code = app.exec()
	conn.close()
	log.info("Exiting with code %s", exit_code)
	return exit_code