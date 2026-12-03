"""A friendly dialog for unexpected errors, on top of guide 01's crash logging."""

import logging
import sys
import traceback

from PySide6.QtWidgets import QApplication, QMessageBox

from foodbank import APP_NAME, paths

log = logging.getLogger(__name__)

_showing = False  # True while the dialog is open, so a burst of errors shows only one


def install_crash_dialog() -> None:
	"""After the existing hook has logged an uncaught exception, tell the person at the computer."""
	previous_hook = sys.excepthook

	def hook(exc_type, exc_value, exc_traceback) -> None:
		previous_hook(exc_type, exc_value, exc_traceback)
		if issubclass(exc_type, KeyboardInterrupt):
			return
		show_crash_dialog("".join(traceback.format_exception(exc_type, exc_value, exc_traceback)))

	sys.excepthook = hook


def show_crash_dialog(details: str) -> None:
	global _showing
	if _showing or QApplication.instance() is None:
		return
	_showing = True
	try:
		_ask(details)
	finally:
		_showing = False


def _ask(details: str) -> None:
	"""Show the dialog (separate from show_crash_dialog so tests can replace it)."""
	box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, "Something went wrong.")
	box.setInformativeText(
		"What you were just doing may not have finished. Everything saved before that is safe: "
		"the program saves after every scan.\n\n"
		"You can keep using the program. If this keeps happening, the details were saved here:\n"
		f"{paths.logs_dir() / 'foodbank.log'}"
	)
	box.setDetailedText(details)
	box.setStandardButtons(QMessageBox.StandardButton.Ok)
	box.exec()
