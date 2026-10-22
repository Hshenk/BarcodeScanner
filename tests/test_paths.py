from foodbank import paths


def test_data_dir_uses_override(data_dir):
    assert paths.data_dir() == data_dir
    assert data_dir.is_dir()


def test_subfolders_are_created_inside_data_dir(data_dir):
    assert paths.backups_dir() == data_dir / "backups"
    assert paths.logs_dir() == data_dir / "logs"
    assert paths.backups_dir().is_dir()
    assert paths.logs_dir().is_dir()


def test_db_path_is_inside_data_dir(data_dir):
    assert paths.db_path() == data_dir / "inventory.db"


def test_default_data_dir_is_next_to_the_program(monkeypatch):
    monkeypatch.delenv(paths.DATA_DIR_ENV_VAR, raising=False)
    assert paths.data_dir() == paths.app_dir() / "data"
