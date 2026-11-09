"""SQLite connection, schema migrations, and small database helpers.

All writes should happen inside `with atomic(conn):` so that each change is
all-or-nothing.
"""

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from foodbank import paths

log = logging.getLogger(__name__)

# Each entry upgrades the database by one version: MIGRATIONS[0] takes it from
# version 0 (empty file) to 1, MIGRATIONS[1] from 1 to 2, and so on.
# Never edit a migration that has shipped; append a new one instead.
MIGRATIONS: list[list[str]] = [
	# Version 1: initial schema
	[
		"""
		CREATE TABLE categories (
			id                  INTEGER PRIMARY KEY,
			name                TEXT    NOT NULL UNIQUE COLLATE NOCASE CHECK (trim(name) <> ''),
			low_stock_threshold INTEGER NOT NULL DEFAULT 0 CHECK (low_stock_threshold >= 0),
			archived            INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
			created_at          TEXT    NOT NULL
		)
		""",
		"""
		CREATE TABLE products (
			id             INTEGER PRIMARY KEY,
			barcode        TEXT    NOT NULL UNIQUE,
			name           TEXT    NOT NULL CHECK (trim(name) <> ''),
			category_id    INTEGER NOT NULL REFERENCES categories(id),
			units_per_scan INTEGER NOT NULL DEFAULT 1 CHECK (units_per_scan >= 1),
			is_custom      INTEGER NOT NULL DEFAULT 0 CHECK (is_custom IN (0, 1)),
			created_at     TEXT    NOT NULL
		)
		""",
		"""
		CREATE TABLE transactions (
			id          INTEGER PRIMARY KEY,
			timestamp   TEXT    NOT NULL,
			category_id INTEGER NOT NULL REFERENCES categories(id),
			product_id  INTEGER REFERENCES products(id),
			quantity    INTEGER NOT NULL,
			reason      TEXT    NOT NULL,
			note        TEXT,
			voided      INTEGER NOT NULL DEFAULT 0 CHECK (voided IN (0, 1)),
			CHECK (
				   (reason = 'donation'                   AND quantity > 0)
				OR (reason IN ('distributed', 'discarded') AND quantity < 0)
				OR (reason IN ('adjustment', 'misc')      AND quantity <> 0)
			)
		)
		""",
		"""
		CREATE TABLE settings (
			key   TEXT PRIMARY KEY,
			value TEXT NOT NULL
		)
		""",
		"CREATE INDEX idx_products_category ON products(category_id)",
		"CREATE INDEX idx_transactions_category ON transactions(category_id)",
		"CREATE INDEX idx_transactions_time ON transactions(timestamp)",
	],
	# Version 2 (guide 07a): a case's barcode can point at the single item it holds.
	[
		"ALTER TABLE products ADD COLUMN contains_product_id INTEGER REFERENCES products(id)",
		"CREATE INDEX idx_products_contains ON products(contains_product_id)",
	],
]

SCHEMA_VERSION = len(MIGRATIONS)


class DatabaseTooNewError(Exception):
	"""The database was created by a newer version of this program."""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
	"""Open a connection with the settings every connection in this program needs.

	`path` defaults to the real database file; pass ":memory:" for a throwaway database.
	"""
	if path is None:
		path = paths.db_path()
	# isolation_level=None: Python won't open transactions behind our back.
	# We manage them explicitly with atomic().
	conn = sqlite3.connect(path, isolation_level=None)
	conn.row_factory = sqlite3.Row
	conn.execute("PRAGMA foreign_keys = ON")
	return conn


def open_database(path: Path | str | None = None) -> sqlite3.Connection:
	"""Connect and bring the schema up to date. This is what the app calls on startup."""
	conn = connect(path)
	try:
		migrate(conn)
	except Exception:
		conn.close()
		raise
	return conn


@contextmanager
def atomic(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
	"""Run the block as one database transaction: commit if it finishes, roll back if it raises.

	Nesting is allowed: an inner atomic() joins the outer one, and everything
	commits or rolls back together.
	"""
	if conn.in_transaction:
		yield conn
		return
	conn.execute("BEGIN")
	try:
		yield conn
	except BaseException:
		conn.execute("ROLLBACK")
		raise
	conn.execute("COMMIT")


def get_schema_version(conn: sqlite3.Connection) -> int:
	return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
	"""Apply any migrations this database hasn't had yet. Returns the resulting version."""
	current = get_schema_version(conn)
	target = len(MIGRATIONS)
	if current > target:
		raise DatabaseTooNewError(
			f"The inventory database is version {current}, but this copy of the "
			f"program only understands up to version {target}. Please use the "
			f"newest copy of the program."
		)
	for version in range(current + 1, target + 1):
		log.info("Upgrading database to version %d", version)
		with atomic(conn):
			for statement in MIGRATIONS[version - 1]:
				conn.execute(statement)
			# PRAGMA values can't be passed as ? parameters; version is our own int.
			conn.execute(f"PRAGMA user_version = {version}")
	return target


def now() -> str:
	"""The current local time in the format stored in the database."""
	return datetime.now().isoformat(sep=" ", timespec="seconds")


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
	row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
	return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
	with atomic(conn):
		conn.execute(
			"INSERT INTO settings (key, value) VALUES (?, ?) "
			"ON CONFLICT (key) DO UPDATE SET value = excluded.value",
			(key, value),
		)
