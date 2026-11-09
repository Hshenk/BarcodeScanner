import sqlite3
from datetime import datetime

import pytest

from foodbank import db


# --- small helpers to insert rows directly (guide 03 replaces these with real functions)


def add_category(conn, name="Canned corn"):
	cursor = conn.execute(
		"INSERT INTO categories (name, created_at) VALUES (?, ?)", (name, db.now())
	)
	return cursor.lastrowid


def add_transaction(conn, category_id, quantity, reason):
	conn.execute(
		"INSERT INTO transactions (timestamp, category_id, quantity, reason) VALUES (?, ?, ?, ?)",
		(db.now(), category_id, quantity, reason),
	)


def table_names(conn):
	rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
	return {row["name"] for row in rows}


# --- schema & migrations


def test_new_database_is_at_latest_version(db_conn):
	assert db.get_schema_version(db_conn) == db.SCHEMA_VERSION
	assert db.SCHEMA_VERSION >= 1


def test_database_file_is_created_in_data_dir(data_dir, db_conn):
	assert (data_dir / "inventory.db").is_file()


def test_all_tables_exist(db_conn):
	assert {"categories", "products", "transactions", "settings"} <= table_names(db_conn)


def test_migrate_twice_is_harmless(db_conn):
	assert db.migrate(db_conn) == db.SCHEMA_VERSION
	assert db.get_schema_version(db_conn) == db.SCHEMA_VERSION


def test_data_survives_reopening(data_dir):
	conn = db.open_database()
	add_category(conn, "Peanut butter")
	conn.close()

	conn = db.open_database()
	names = [row["name"] for row in conn.execute("SELECT name FROM categories")]
	conn.close()
	assert names == ["Peanut butter"]


def test_database_from_newer_program_is_refused():
	conn = db.connect(":memory:")
	conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
	with pytest.raises(db.DatabaseTooNewError):
		db.migrate(conn)


def test_failed_migration_changes_nothing(db_conn, monkeypatch):
	broken_migration = [
		"CREATE TABLE half_done (id INTEGER PRIMARY KEY)",
		"THIS IS NOT VALID SQL",
	]
	monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS + [broken_migration])

	with pytest.raises(sqlite3.OperationalError):
		db.migrate(db_conn)

	assert db.get_schema_version(db_conn) == db.SCHEMA_VERSION
	assert "half_done" not in table_names(db_conn)


# --- constraints


def test_foreign_keys_are_enforced(db_conn):
	with pytest.raises(sqlite3.IntegrityError):
		db_conn.execute(
			"INSERT INTO products (barcode, name, category_id, created_at) VALUES (?, ?, ?, ?)",
			("012345678905", "Mystery item", 999, db.now()),
		)


def test_category_names_are_unique_ignoring_case(db_conn):
	add_category(db_conn, "Canned Corn")
	with pytest.raises(sqlite3.IntegrityError):
		add_category(db_conn, "canned corn")


def test_blank_category_name_is_rejected(db_conn):
	with pytest.raises(sqlite3.IntegrityError):
		add_category(db_conn, "   ")


@pytest.mark.parametrize(
	"reason, quantity, allowed",
	[
		("donation", 5, True),
		("donation", -5, False),
		("distributed", -3, True),
		("distributed", 3, False),
		("discarded", -1, True),
		("discarded", 1, False),
		("adjustment", 2, True),
		("adjustment", -2, True),
		("adjustment", 0, False),
		("misc", 4, True),
		("misc", -4, True),
		("misc", 0, False),
		("stolen by raccoons", -1, False),
	],
)
def test_transaction_quantity_and_reason_rules(db_conn, reason, quantity, allowed):
	category_id = add_category(db_conn)
	if allowed:
		add_transaction(db_conn, category_id, quantity, reason)
	else:
		with pytest.raises(sqlite3.IntegrityError):
			add_transaction(db_conn, category_id, quantity, reason)


# --- atomic()


def test_atomic_commits_on_success(db_conn):
	with db.atomic(db_conn):
		add_category(db_conn, "Pasta")
	assert not db_conn.in_transaction
	assert db_conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 1


def test_atomic_rolls_back_on_error(db_conn):
	with pytest.raises(RuntimeError):
		with db.atomic(db_conn):
			add_category(db_conn, "Pasta")
			raise RuntimeError("something went wrong halfway")
	assert db_conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0


def test_nested_atomic_rolls_back_everything(db_conn):
	with pytest.raises(RuntimeError):
		with db.atomic(db_conn):
			add_category(db_conn, "Pasta")
			with db.atomic(db_conn):
				add_category(db_conn, "Rice")
			raise RuntimeError("outer block fails after inner block finished")
	assert db_conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0


# --- settings & timestamps


def test_settings_round_trip(db_conn):
	assert db.get_setting(db_conn, "food_bank_name") is None
	assert db.get_setting(db_conn, "food_bank_name", "Unnamed") == "Unnamed"

	db.set_setting(db_conn, "food_bank_name", "County Food Bank")
	db.set_setting(db_conn, "food_bank_name", "Valley Food Bank")  # overwrite, not duplicate
	assert db.get_setting(db_conn, "food_bank_name") == "Valley Food Bank"


def test_now_format():
	stamp = db.now()
	assert len(stamp) == len("2026-10-21 14:05:09")
	assert datetime.fromisoformat(stamp)  # parses without error


# --- migration 2 (guide 07a)


def test_upgrading_a_version_1_database_keeps_its_data(data_dir, monkeypatch):
    all_migrations = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", all_migrations[:1])
    conn = db.open_database()
    category_id = add_category(conn, "Canned corn")
    conn.execute(
        "INSERT INTO products (barcode, name, category_id, created_at) VALUES (?, ?, ?, ?)",
        ("0036000291452", "Corn 15oz", category_id, db.now()),
    )
    conn.close()

    monkeypatch.setattr(db, "MIGRATIONS", all_migrations)
    conn = db.open_database()
    row = conn.execute("SELECT name, contains_product_id FROM products").fetchone()
    version = db.get_schema_version(conn)
    conn.close()
    assert version == len(all_migrations) >= 2
    assert (row["name"], row["contains_product_id"]) == ("Corn 15oz", None)


def test_case_link_must_point_at_an_existing_product(db_conn):
    category_id = add_category(db_conn)
    with pytest.raises(sqlite3.IntegrityError):
        db_conn.execute(
            "INSERT INTO products (barcode, name, category_id, created_at, contains_product_id) "
            "VALUES (?, ?, ?, ?, ?)",
            ("10036000291459", "Corn case", category_id, db.now(), 999),
        )
