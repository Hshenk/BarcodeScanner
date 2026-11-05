import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel

from foodbank import inventory as inv
from foodbank.ui.new_item_dialog import DEFAULT_CASE_SIZE, NewItemDialog

BARCODE = "041196910759"


@pytest.fixture
def categories(db_conn):
	"""Three categories, created out of alphabetical order."""
	return {name: inv.create_category(db_conn, name) for name in ["Soup", "Canned corn", "Pasta"]}


@pytest.fixture
def make_dialog(qapp, db_conn):
	"""Build dialogs with no online lookup unless a fake lookup function is given."""
	dialogs = []

	def make(barcode=BARCODE, lookup_function=None, **kwargs):
		dialog = NewItemDialog(db_conn, barcode, lookup_function=lookup_function, **kwargs)
		dialogs.append(dialog)
		return dialog

	yield make
	for dialog in dialogs:
		dialog.close()
		dialog.deleteLater()


def wait_for(condition, timeout=3.0):
	"""Let Qt process events (including queued signals from threads) until condition() is true."""
	deadline = time.monotonic() + timeout
	while not condition():
		if time.monotonic() > deadline:
			raise AssertionError("timed out waiting for condition")
		QTest.qWait(10)


def fill(dialog, name="Beef & Vegetable Soup", category="Soup"):
	dialog.name_edit.setText(name)
	dialog.category_box.setEditText(category)


# --- what the dialog shows


def test_shows_the_barcode_and_save_text(make_dialog):
	dialog = make_dialog(save_text="Save and add it")
	assert any(BARCODE in label.text() for label in dialog.findChildren(QLabel))
	assert dialog.save_button.text() == "Save and add it"
	assert dialog.product is None


def test_lists_categories_alphabetically_and_starts_empty(make_dialog, categories):
	dialog = make_dialog()
	box = dialog.category_box
	assert [box.itemText(i) for i in range(box.count())] == ["Canned corn", "Pasta", "Soup"]
	assert box.currentText() == ""
	assert "Pick a category" in dialog.category_hint.text()


def test_archived_categories_are_not_offered(make_dialog, db_conn, categories):
	db_conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (categories["Pasta"].id,))
	box = make_dialog().category_box
	assert [box.itemText(i) for i in range(box.count())] == ["Canned corn", "Soup"]


def test_default_category_is_preselected(make_dialog, categories):
	dialog = make_dialog(default_category_id=categories["Soup"].id)
	assert dialog.category_box.currentText() == "Soup"
	assert dialog.category_hint.text() == ""


def test_unknown_default_category_is_ignored(make_dialog, categories):
	assert make_dialog(default_category_id=999).category_box.currentText() == ""


@pytest.mark.parametrize(
	"typed, expected_hint",
	[
		("soup", ""),
		("  SOUP ", ""),
		("Canned  soup", '"Canned soup" is a new category and will be created.'),
		("", "Pick a category"),
	],
)
def test_category_hint_says_whether_a_category_will_be_created(make_dialog, categories, typed, expected_hint):
	dialog = make_dialog()
	dialog.category_box.setEditText("x")
	dialog.category_box.setEditText(typed)
	if expected_hint:
		assert expected_hint in dialog.category_hint.text()
	else:
		assert dialog.category_hint.text() == ""


# --- saving


def test_save_with_existing_category(make_dialog, db_conn, categories):
	dialog = make_dialog()
	fill(dialog, category="soup")
	dialog.save_button.click()

	assert dialog.result() == QDialog.DialogCode.Accepted.value
	assert dialog.product.name == "Beef & Vegetable Soup"
	assert dialog.product.category_id == categories["Soup"].id
	assert dialog.product.units_per_scan == 1
	assert inv.find_product_by_barcode(db_conn, BARCODE) == dialog.product
	assert len(inv.list_categories(db_conn)) == 3


def test_save_creates_new_category(make_dialog, db_conn, categories):
	dialog = make_dialog()
	fill(dialog, category="Canned soup")
	dialog.save_button.click()
	assert inv.get_category(db_conn, dialog.product.category_id).name == "Canned soup"


def test_case_size_is_only_used_when_checked(make_dialog, categories):
	dialog = make_dialog()
	assert not dialog.units_box.isEnabled()
	assert dialog.units_box.value() == DEFAULT_CASE_SIZE

	dialog.case_check.setChecked(True)
	assert dialog.units_box.isEnabled()
	dialog.units_box.setValue(24)
	fill(dialog)
	dialog.save_button.click()
	assert dialog.product.units_per_scan == 24


def test_unchecked_case_ignores_the_case_size(make_dialog, categories):
	dialog = make_dialog()
	dialog.units_box.setValue(24)
	fill(dialog)
	dialog.save_button.click()
	assert dialog.product.units_per_scan == 1


@pytest.mark.parametrize(
	"name, category, message",
	[
		("041196910759", "Soup", "looks like a barcode"),
		("   ", "Soup", "enter a product name"),
		("Beef soup", "  ", "enter a category name"),
	],
)
def test_invalid_input_shows_error_and_keeps_dialog_open(make_dialog, db_conn, categories, name, category, message):
	dialog = make_dialog()
	fill(dialog, name=name, category=category)
	dialog.save_button.click()

	assert message in dialog.error_label.text()
	assert not dialog.error_label.isHidden()
	assert dialog.result() != QDialog.DialogCode.Accepted.value
	assert dialog.product is None
	assert inv.find_product_by_barcode(db_conn, BARCODE) is None


def test_barcode_registered_meanwhile_shows_error(make_dialog, db_conn, categories):
	dialog = make_dialog()
	inv.register_product(db_conn, BARCODE, "Someone else's entry", "Soup")
	fill(dialog)
	dialog.save_button.click()
	assert "already registered" in dialog.error_label.text()


def test_enter_key_does_not_save(make_dialog, categories):
	dialog = make_dialog()
	dialog.show()
	fill(dialog)
	assert not dialog.save_button.isDefault()
	assert not dialog.save_button.autoDefault()
	assert not dialog.cancel_button.autoDefault()

	QTest.keyClick(dialog.name_edit, Qt.Key.Key_Return)

	assert dialog.isVisible()
	assert dialog.product is None


def test_cancel_saves_nothing(make_dialog, db_conn, categories):
	dialog = make_dialog()
	fill(dialog)
	dialog.cancel_button.click()
	assert dialog.result() == QDialog.DialogCode.Rejected.value
	assert dialog.product is None
	assert inv.find_product_by_barcode(db_conn, BARCODE) is None


# --- online name lookup (fake lookup functions; no network)


def test_lookup_fills_an_empty_name(make_dialog):
	calls = []

	def fake_lookup(barcode):
		calls.append((barcode, threading.current_thread() is threading.main_thread()))
		return "Progresso Beef & Vegetable Soup 18.5 oz."

	dialog = make_dialog(lookup_function=fake_lookup)
	wait_for(lambda: dialog.name_edit.text() != "")

	assert dialog.name_edit.text() == "Progresso Beef & Vegetable Soup 18.5 oz."
	assert "Name found online" in dialog.lookup_status.text()
	assert calls == [(BARCODE, False)]  # called once, in a background thread


def test_lookup_runs_in_background_and_never_overwrites_typing(make_dialog):
	release = threading.Event()

	def slow_lookup(barcode):
		release.wait(timeout=5)
		return "Progresso Beef & Vegetable Soup"

	dialog = make_dialog(lookup_function=slow_lookup)
	# The dialog is fully usable while the lookup is still waiting.
	assert "Looking up" in dialog.lookup_status.text()
	dialog.name_edit.setText("Beef soup")
	release.set()

	wait_for(lambda: "Looking up" not in dialog.lookup_status.text())
	assert dialog.name_edit.text() == "Beef soup"
	assert "Name found online: Progresso Beef & Vegetable Soup" in dialog.lookup_status.text()


def test_lookup_with_no_result(make_dialog):
	dialog = make_dialog(lookup_function=lambda barcode: None)
	wait_for(lambda: "Looking up" not in dialog.lookup_status.text())
	assert "No name found online" in dialog.lookup_status.text()
	assert dialog.name_edit.text() == ""


def test_lookup_that_crashes_is_treated_as_no_result(make_dialog, caplog):
	def broken_lookup(barcode):
		raise RuntimeError("bug in lookup")

	dialog = make_dialog(lookup_function=broken_lookup)
	wait_for(lambda: "Looking up" not in dialog.lookup_status.text())
	assert "No name found online" in dialog.lookup_status.text()
	assert "crashed" in caplog.text


def test_custom_codes_are_not_looked_up(make_dialog):
	calls = []
	dialog = make_dialog(barcode="FB00042", lookup_function=calls.append)
	QTest.qWait(50)
	assert calls == []
	assert dialog.lookup_status.text() == ""
