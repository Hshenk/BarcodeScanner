import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from foodbank import inventory as inv
from foodbank.ui.edit_item_dialog import EditItemDialog

CAN_BARCODE = "036000291452"
CASE_BARCODE = "10036000291459"
HALF_CASE_BARCODE = "20036000291456"
SOUP_BARCODE = "4006381333931"

CAN_LABEL = "Corn 15oz  ·  Canned corn"
SOUP_LABEL = "Tomato soup  ·  Soup"


@pytest.fixture
def stock(db_conn):
	corn = inv.create_category(db_conn, "Canned corn")
	soup_category = inv.create_category(db_conn, "Soup")
	can = inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)
	case = inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	soup = inv.create_product(db_conn, SOUP_BARCODE, "Tomato soup", soup_category.id)
	loose = inv.create_product(db_conn, HALF_CASE_BARCODE, "Soup case", soup_category.id, units_per_scan=12)
	return {"corn": corn, "soup_category": soup_category, "can": can, "case": case, "soup": soup, "loose": loose}


@pytest.fixture
def open_dialog(qapp, db_conn):
	dialogs = []

	def make(product):
		dialog = EditItemDialog(db_conn, product.id)
		dialogs.append(dialog)
		return dialog

	yield make
	for dialog in dialogs:
		dialog.close()
		dialog.deleteLater()


# --- what the dialog shows


def test_shows_the_current_values_of_a_single_item(open_dialog, stock):
	dialog = open_dialog(stock["soup"])
	assert dialog.name_edit.text() == "Tomato soup"
	assert dialog.category_box.currentText() == "Soup"
	assert dialog.units_box.value() == 1
	assert dialog.contains_box.currentText() == ""
	assert dialog.contains_box.isEnabled()
	assert dialog.category_box.isEnabled()
	assert "this item's own count" in dialog.counts_hint.text()
	assert dialog.linked_section.isHidden()
	assert dialog.changed is False


def test_shows_a_linked_case(open_dialog, stock):
	dialog = open_dialog(stock["case"])
	assert dialog.units_box.value() == 24
	assert dialog.contains_box.currentText() == CAN_LABEL
	assert not dialog.category_box.isEnabled()
	assert 'adds 24 to "Corn 15oz"' in dialog.counts_hint.text()


def test_item_with_linked_barcodes_lists_them_and_cannot_be_linked(open_dialog, stock):
	dialog = open_dialog(stock["can"])
	assert not dialog.linked_section.isHidden()
	assert dialog.linked_table.rowCount() == 1
	assert [dialog.linked_table.item(0, c).text() for c in range(3)] == ["Corn case", CASE_BARCODE, "24"]
	assert not dialog.contains_box.isEnabled()
	assert "1 other barcode counts toward this item" in dialog.counts_hint.text()


def test_targets_are_other_single_items(open_dialog, stock):
	box = open_dialog(stock["soup"]).contains_box
	assert [box.itemText(i) for i in range(box.count())] == [CAN_LABEL]  # not itself, no cases


def test_category_hints(open_dialog, stock):
	dialog = open_dialog(stock["soup"])
	assert dialog.category_hint.text() == ""
	dialog.category_box.setEditText("canned CORN")
	assert "history moves along" in dialog.category_hint.text()
	dialog.category_box.setEditText("Pantry staples")
	assert '"Pantry staples" is a new category' in dialog.category_hint.text()
	dialog.category_box.setEditText(" soup ")
	assert dialog.category_hint.text() == ""


def test_picking_a_target_locks_the_category(open_dialog, stock):
	dialog = open_dialog(stock["loose"])
	dialog.contains_box.setEditText(SOUP_LABEL)
	assert dialog.category_box.currentText() == "Soup"
	assert not dialog.category_box.isEnabled()
	assert 'adds 12 to "Tomato soup"' in dialog.counts_hint.text()
	dialog.units_box.setValue(6)
	assert 'adds 6 to "Tomato soup"' in dialog.counts_hint.text()


def test_unknown_target_text_warns(open_dialog, stock):
	dialog = open_dialog(stock["loose"])
	dialog.contains_box.setEditText("Tomato")
	assert "Pick the item from the list" in dialog.counts_hint.text()
	assert dialog.category_box.isEnabled()


# --- saving


def test_save_rename_and_move(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["soup"])
	dialog.name_edit.setText("Tomato soup 10oz")
	dialog.category_box.setEditText("Canned corn")
	dialog.save_button.click()

	assert dialog.result() == QDialog.DialogCode.Accepted.value
	assert dialog.changed is True
	assert dialog.product.name == "Tomato soup 10oz"
	assert dialog.product.category_id == stock["corn"].id


def test_save_links_a_loose_case(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["loose"])
	dialog.contains_box.setEditText(SOUP_LABEL)
	dialog.save_button.click()
	assert dialog.product.contains_product_id == stock["soup"].id
	assert inv.list_linked_products(db_conn, stock["soup"].id) == [dialog.product]


def test_save_unlinks_a_case(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["case"])
	dialog.contains_box.setEditText("")
	assert dialog.category_box.isEnabled()
	dialog.save_button.click()
	assert dialog.product.contains_product_id is None
	assert dialog.product.category_id == stock["corn"].id


def test_save_with_unknown_target_is_refused(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["loose"])
	dialog.contains_box.setEditText("Tomato")
	dialog.save_button.click()
	assert "Pick the item from the list" in dialog.error_label.text()
	assert not dialog.error_label.isHidden()
	assert dialog.changed is False
	assert inv.get_product(db_conn, stock["loose"].id).contains_product_id is None


def test_save_errors_from_inventory_are_shown(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["soup"])
	dialog.name_edit.setText("   ")
	dialog.save_button.click()
	assert "enter a product name" in dialog.error_label.text()
	assert dialog.result() != QDialog.DialogCode.Accepted.value
	assert inv.get_product(db_conn, stock["soup"].id).name == "Tomato soup"


def test_saving_unchanged_values_works(open_dialog, db_conn, stock):
	for product in (stock["can"], stock["case"], stock["soup"], stock["loose"]):
		dialog = open_dialog(product)
		dialog.save_button.click()
		assert dialog.changed is True
		assert inv.get_product(db_conn, product.id) == product


def test_already_linked_to_an_archived_item_still_saves(open_dialog, db_conn, stock):
	inv.archive_category(db_conn, stock["corn"].id)
	dialog = open_dialog(stock["case"])
	assert dialog.contains_box.currentText() == CAN_LABEL
	dialog.save_button.click()
	assert dialog.product.contains_product_id == stock["can"].id


def test_enter_does_not_save(open_dialog, stock):
	dialog = open_dialog(stock["soup"])
	dialog.show()
	dialog.name_edit.setText("Changed")
	QTest.keyClick(dialog.name_edit, Qt.Key.Key_Return)
	assert dialog.isVisible()
	assert dialog.changed is False


def test_cancel_saves_nothing(open_dialog, db_conn, stock):
	dialog = open_dialog(stock["soup"])
	dialog.name_edit.setText("Changed")
	dialog.cancel_button.click()
	assert dialog.changed is False
	assert inv.get_product(db_conn, stock["soup"].id).name == "Tomato soup"


# --- editing linked barcodes from the item's dialog


def test_edit_selected_linked_barcode(open_dialog, db_conn, stock, monkeypatch):
	dialog = open_dialog(stock["can"])
	assert not dialog.edit_linked_button.isEnabled()
	opened = []

	def fake_editor(product_id):
		opened.append(product_id)
		inv.update_product(db_conn, product_id, "Corn case", "Canned corn", 24, None)  # unlink it
		return True

	monkeypatch.setattr(dialog, "_open_editor", fake_editor)
	dialog.linked_table.selectRow(0)
	assert dialog.edit_linked_button.isEnabled()
	dialog.edit_linked_button.click()

	assert opened == [stock["case"].id]
	assert dialog.changed is True  # even if this dialog is cancelled now, the caller must refresh
	assert dialog.linked_section.isHidden()
	assert dialog.contains_box.isEnabled()


def test_nested_edit_without_changes_keeps_changed_false(open_dialog, stock, monkeypatch):
	dialog = open_dialog(stock["can"])
	monkeypatch.setattr(dialog, "_open_editor", lambda product_id: False)
	dialog.linked_table.selectRow(0)
	dialog.edit_linked()
	assert dialog.changed is False
	assert dialog.linked_table.rowCount() == 1
