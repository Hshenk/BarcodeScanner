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
