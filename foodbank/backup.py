"""Database backups: safe copies of the live database, checked, named by time, and pruned.

No Qt here. Backups are made with SQLite's backup API, which copies a consistent snapshot
even while the program has the database open.
"""

import contextlib
import logging
import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from foodbank import db

log = logging.getLogger(__name__)

DAILY_PREFIX = "inventory-"
UPGRADE_PREFIX = "before-upgrade-"
TIME_FORMAT = "%Y-%m-%d-%H%M%S"
KEEP_DAILY = 30
KEEP_EXTRA = 10
KEEP_UPGRADE = 5


class BackupError(Exception):
	"""A backup couldn't be made or failed its check. The message is written for people."""


@dataclass(frozen=True)
class BackupResult:
	path: Path
	extra_error: str | None = None  # set if the backup worked but the extra copy didn't


def backup_to(conn: sqlite3.Connection, folder: Path, name: str) -> Path:
	"""Copy the database into folder/name, check the copy, and only then give it its real name."""
	folder.mkdir(parents=True, exist_ok=True)
	target = folder / name
	partial = folder / f"{name}.partial"
	try:
		with contextlib.closing(sqlite3.connect(partial)) as destination:
			conn.backup(destination)
		check_integrity(partial)
		os.replace(partial, target)
	finally:
		with contextlib.suppress(OSError):
			partial.unlink(missing_ok=True)
	return target


def check_integrity(path: Path) -> None:
	"""Raise BackupError unless SQLite says the database file is intact."""
	try:
		with contextlib.closing(sqlite3.connect(path)) as conn:
			result = conn.execute("PRAGMA quick_check").fetchone()[0]
	except sqlite3.DatabaseError as error:
		raise BackupError(f"{path.name} isn't a usable database ({error}).") from error
	if result != "ok":
		raise BackupError(f"{path.name} failed its check: {result}")


def list_backups(folder: Path, prefix: str = DAILY_PREFIX) -> list[Path]:
	"""Backups in a folder, oldest first (the names sort by time)."""
	if not folder.is_dir():
		return []
	return sorted(folder.glob(f"{prefix}*.db"))


def latest_backup(folder: Path, prefix: str = DAILY_PREFIX) -> Path | None:
	backups = list_backups(folder, prefix)
	return backups[-1] if backups else None


def backup_time(path: Path, prefix: str = DAILY_PREFIX) -> datetime:
	"""When a backup was made, read from its name: inventory-2026-11-24-091233.db -> 2026-11-24 09:12:33."""
	return datetime.strptime(path.stem[len(prefix):], TIME_FORMAT)


def prune(folder: Path, keep: int, prefix: str = DAILY_PREFIX) -> list[Path]:
	"""Delete all but the newest `keep` backups. Returns what was deleted."""
	backups = list_backups(folder, prefix)
	doomed = backups[:-keep] if keep > 0 else backups
	for path in doomed:
		path.unlink()
		log.info("Deleted old backup %s", path.name)
	return doomed


def daily_backup_needed(folder: Path, today: date) -> bool:
	latest = latest_backup(folder)
	return latest is None or backup_time(latest).date() != today


def make_daily_backup(
	conn: sqlite3.Connection,
	folder: Path,
	extra_folder: Path | None = None,
	now: datetime | None = None,
) -> BackupResult:
	"""Back up into `folder` (keeping the newest 30), and copy to `extra_folder` too if one is set."""
	name = f"{DAILY_PREFIX}{(now or datetime.now()).strftime(TIME_FORMAT)}.db"
	path = backup_to(conn, folder, name)
	log.info("Backed up the database to %s", path)
	prune(folder, KEEP_DAILY)

	if extra_folder is None:
		return BackupResult(path)
	try:
		if not extra_folder.is_dir():
			raise OSError(f"the folder {extra_folder} can't be found")
		partial = extra_folder / f"{name}.partial"
		shutil.copyfile(path, partial)
		os.replace(partial, extra_folder / name)
		prune(extra_folder, KEEP_EXTRA)
	except OSError as error:
		reason = error.strerror or str(error)
		log.warning("Couldn't copy the backup to %s: %s", extra_folder, reason)
		return BackupResult(path, extra_error=reason)
	return BackupResult(path)


def backup_before_upgrade(db_file: Path, folder: Path) -> Path | None:
	"""If the database is about to be upgraded to a newer schema, back it up first."""
	if not db_file.exists():
		return None
	with contextlib.closing(sqlite3.connect(db_file)) as conn:
		version = conn.execute("PRAGMA user_version").fetchone()[0]
		if version == 0 or version >= db.SCHEMA_VERSION:
			return None
		name = f"{UPGRADE_PREFIX}v{version}-{datetime.now().strftime(TIME_FORMAT)}.db"
		path = backup_to(conn, folder, name)
	log.info("Backed up the database before upgrading it from version %d: %s", version, path)
	prune(folder, KEEP_UPGRADE, UPGRADE_PREFIX)
	return path
