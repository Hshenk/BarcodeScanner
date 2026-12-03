import contextlib
import sqlite3
from datetime import date, datetime

import pytest

from foodbank import backup, db
from foodbank import inventory as inv
from foodbank.backup import BackupError


@pytest.fixture
def stock(db_conn):
	corn = inv.create_category(db_conn, "Canned corn")
	can = inv.create_product(db_conn, "036000291452", "Corn 15oz", corn.id)
	inv.add_stock(db_conn, can.id, count=12)
	return {"corn": corn, "can": can}


def stock_in(path, category_name="Canned corn"):
	"""Open a backup file read-only through our own code and return a category's stock."""
	with contextlib.closing(db.connect(path)) as conn:
		return inv.get_stock(conn, inv.find_category_by_name(conn, category_name).id)


def make_files(folder, names):
	folder.mkdir(parents=True, exist_ok=True)
	for name in names:
		(folder / name).write_bytes(b"")


# --- making and checking a backup


def test_backup_is_a_complete_working_copy(db_conn, stock, tmp_path):
	path = backup.backup_to(db_conn, tmp_path / "backups", "copy.db")
	assert path == tmp_path / "backups" / "copy.db"
	assert stock_in(path) == 12
	with contextlib.closing(sqlite3.connect(path)) as conn:
		assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
	assert [p.name for p in (tmp_path / "backups").iterdir()] == ["copy.db"]  # no .partial left


def test_backup_while_the_program_keeps_working(db_conn, stock, tmp_path):
	first = backup.backup_to(db_conn, tmp_path, "first.db")
	inv.add_stock(db_conn, stock["can"].id, count=3)  # the live database is still usable
	second = backup.backup_to(db_conn, tmp_path, "second.db")
	assert (stock_in(first), stock_in(second)) == (12, 15)


def test_check_integrity_accepts_a_good_file(db_conn, stock, tmp_path):
	backup.check_integrity(backup.backup_to(db_conn, tmp_path, "good.db"))


@pytest.mark.parametrize("content", [b"this is not a database at all", b"SQLite format 3\x00" + b"\xff" * 5000])
def test_check_integrity_rejects_damaged_files(tmp_path, content):
	path = tmp_path / "damaged.db"
	path.write_bytes(content)
	with pytest.raises(BackupError, match="damaged.db"):
		backup.check_integrity(path)


def test_failed_check_leaves_no_files(db_conn, stock, tmp_path, monkeypatch):
	def always_fail(path):
		raise BackupError("bad")

	monkeypatch.setattr(backup, "check_integrity", always_fail)
	with pytest.raises(BackupError):
		backup.backup_to(db_conn, tmp_path / "out", "copy.db")
	assert list((tmp_path / "out").iterdir()) == []


# --- names, listing, pruning


def test_list_backups_oldest_first_and_only_matching_files(tmp_path):
	make_files(tmp_path, [
		"inventory-2026-11-24-091233.db",
		"inventory-2026-11-02-170000.db",
		"inventory-2026-11-24-091233.db.partial",
		"before-upgrade-v1-2026-11-01-080000.db",
		"notes.txt",
	])
	assert [p.name for p in backup.list_backups(tmp_path)] == [
		"inventory-2026-11-02-170000.db",
		"inventory-2026-11-24-091233.db",
	]
	assert backup.latest_backup(tmp_path).name == "inventory-2026-11-24-091233.db"
	assert [p.name for p in backup.list_backups(tmp_path, backup.UPGRADE_PREFIX)] == ["before-upgrade-v1-2026-11-01-080000.db"]


def test_missing_folder_has_no_backups(tmp_path):
	assert backup.list_backups(tmp_path / "nope") == []
	assert backup.latest_backup(tmp_path / "nope") is None


def test_backup_time_comes_from_the_name(tmp_path):
	assert backup.backup_time(tmp_path / "inventory-2026-11-24-091233.db") == datetime(2026, 11, 24, 9, 12, 33)


def test_prune_keeps_the_newest(tmp_path):
	names = [f"inventory-2026-11-{day:02d}-120000.db" for day in range(1, 8)]
	make_files(tmp_path, names + ["before-upgrade-v1-2026-10-01-120000.db"])
	deleted = backup.prune(tmp_path, keep=3)
	assert [p.name for p in deleted] == names[:4]
	assert [p.name for p in backup.list_backups(tmp_path)] == names[4:]
	assert (tmp_path / "before-upgrade-v1-2026-10-01-120000.db").exists()  # other prefixes untouched


def test_prune_with_fewer_than_keep_deletes_nothing(tmp_path):
	make_files(tmp_path, ["inventory-2026-11-01-120000.db"])
	assert backup.prune(tmp_path, keep=30) == []


def test_daily_backup_needed(tmp_path):
	assert backup.daily_backup_needed(tmp_path, date(2026, 11, 24))
	make_files(tmp_path, ["inventory-2026-11-23-235959.db"])
	assert backup.daily_backup_needed(tmp_path, date(2026, 11, 24))
	make_files(tmp_path, ["inventory-2026-11-24-000001.db"])
	assert not backup.daily_backup_needed(tmp_path, date(2026, 11, 24))


# --- daily backups


def test_make_daily_backup_names_by_time_and_prunes(db_conn, stock, tmp_path):
	folder = tmp_path / "backups"
	make_files(folder, [f"inventory-2026-10-{day:02d}-120000.db" for day in range(1, 31)])  # 30 old ones
	result = backup.make_daily_backup(db_conn, folder, now=datetime(2026, 11, 24, 9, 12, 33))
	assert result.path.name == "inventory-2026-11-24-091233.db"
	assert result.extra_error is None
	backups = backup.list_backups(folder)
	assert len(backups) == backup.KEEP_DAILY
	assert backups[0].name == "inventory-2026-10-02-120000.db"  # the oldest one was pruned
	assert stock_in(result.path) == 12


def test_extra_copy(db_conn, stock, tmp_path):
	extra = tmp_path / "USB stick"
	extra.mkdir()
	make_files(extra, [f"inventory-2026-10-{day:02d}-120000.db" for day in range(1, 11)])
	result = backup.make_daily_backup(db_conn, tmp_path / "backups", extra, now=datetime(2026, 11, 24, 9, 0, 0))
	assert result.extra_error is None
	copies = backup.list_backups(extra)
	assert len(copies) == backup.KEEP_EXTRA
	assert copies[-1].name == "inventory-2026-11-24-090000.db"
	assert stock_in(copies[-1]) == 12


def test_extra_copy_failure_still_keeps_the_backup(db_conn, stock, tmp_path):
	result = backup.make_daily_backup(db_conn, tmp_path / "backups", tmp_path / "unplugged USB stick")
	assert result.path.exists()
	assert "can't be found" in result.extra_error


# --- before upgrades


def make_version_1_database(path):
	with contextlib.closing(sqlite3.connect(path)) as conn:
		for statement in db.MIGRATIONS[0]:
			conn.execute(statement)
		conn.execute("PRAGMA user_version = 1")
		conn.execute("INSERT INTO categories (name, created_at) VALUES ('Old data', '2026-01-01 00:00:00')")
		conn.commit()


def test_backup_before_upgrade(tmp_path):
	db_file = tmp_path / "inventory.db"
	make_version_1_database(db_file)
	path = backup.backup_before_upgrade(db_file, tmp_path / "backups")
	assert path.name.startswith("before-upgrade-v1-")
	with contextlib.closing(sqlite3.connect(path)) as conn:
		assert conn.execute("PRAGMA user_version").fetchone()[0] == 1  # the copy is from before the upgrade
		assert conn.execute("SELECT name FROM categories").fetchone()[0] == "Old data"


def test_no_upgrade_backup_when_nothing_to_upgrade(db_conn, tmp_path, data_dir):
	from foodbank import paths

	assert backup.backup_before_upgrade(paths.db_path(), tmp_path / "backups") is None  # already current
	assert backup.backup_before_upgrade(tmp_path / "missing.db", tmp_path / "backups") is None
	empty = tmp_path / "empty.db"
	sqlite3.connect(empty).close()
	assert backup.backup_before_upgrade(empty, tmp_path / "backups") is None  # version 0: nothing to save


def test_upgrade_backups_keep_the_newest_five(tmp_path):
	folder = tmp_path / "backups"
	make_files(folder, [f"before-upgrade-v1-2026-0{month}-01-120000.db" for month in range(1, 8)])
	db_file = tmp_path / "inventory.db"
	make_version_1_database(db_file)
	backup.backup_before_upgrade(db_file, folder)
	assert len(backup.list_backups(folder, backup.UPGRADE_PREFIX)) == backup.KEEP_UPGRADE


def test_damaged_database_stops_the_upgrade_backup(tmp_path):
	db_file = tmp_path / "inventory.db"
	db_file.write_bytes(b"definitely not sqlite")
	with pytest.raises(sqlite3.DatabaseError):
		backup.backup_before_upgrade(db_file, tmp_path / "backups")
