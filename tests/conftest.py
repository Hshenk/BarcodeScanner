import pytest

from foodbank import paths


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Redirect the program's data folder to a fresh temporary directory."""
    folder = tmp_path / "data"
    monkeypatch.setenv(paths.DATA_DIR_ENV_VAR, str(folder))
    return folder
