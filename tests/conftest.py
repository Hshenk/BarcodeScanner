import gc
import os

# Draw Qt windows in memory instead of on screen while testing. This must be set
# before the QApplication is created; setdefault lets you override it from the
# command line (e.g. $env:QT_QPA_PLATFORM = "windows") to watch a test run.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from foodbank import db, paths


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
	"""Redirect the program's data folder to a fresh temporary directory."""
	folder = tmp_path / "data"
	monkeypatch.setenv(paths.DATA_DIR_ENV_VAR, str(folder))
	return folder


@pytest.fixture
def db_conn(data_dir):
	"""A fresh, fully migrated database in the temporary data folder."""
	conn = db.open_database()
	yield conn
	conn.close()


@pytest.fixture(scope="session")
def qapp():
	"""The single QApplication that every Qt test needs (Qt allows only one per process)."""
	from PySide6.QtCore import QEvent
	from PySide6.QtWidgets import QApplication

	app = QApplication.instance() or QApplication([])
	yield app
	# Delete every window the tests left behind while Qt is still fully running.
	# Leaving them for Python's own shutdown can crash the process after the tests
	# have passed, which makes pytest's exit code unreliable (build.py relies on it).
	app.closeAllWindows()
	for widget in app.topLevelWidgets():
		widget.deleteLater()
	app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
	app.processEvents()
	gc.collect()
