"""Application startup."""

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from foodbank import APP_NAME, __version__, paths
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

	window = MainWindow()
	window.show()

	exit_code = app.exec()
	log.info("Exiting with code %s", exit_code)
	return exit_code