"""Logging to a rotating file, plus capturing uncaught exceptions."""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from foodbank import paths

LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3

def setup_logging(level: int = logging.INFO) -> Path:
	"""Configure the root logger. Returns the path of the log file."""
	log_file = paths.logs_dir() / "foodbank.log"
	formatter = logging.Formatter(LOG_FORMAT)

	file_handler = RotatingFileHandler(
		log_file, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
	)
	file_handler.setFormatter(formatter)

	root = logging.getLogger()
	root.setLevel(level)
	root.addHandler(file_handler)

	# A windowed PyInstaller build has no console, so sys.stderr is None there.
	if sys.stderr is not None:
		console_handler = logging.StreamHandler()
		console_handler.setFormatter(formatter)
		root.addHandler(console_handler)

	sys.excepthook = _log_uncaught_exception
	return log_file

def _log_uncaught_exception(exc_type, exc_value, exc_traceback) -> None:
	if issubclass(exc_type, KeyboardInterrupt):
		sys.__excepthook__(exc_type, exc_value, exc_traceback)
		return
	logging.getLogger("foodbank").critical(
		"Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback)
	)