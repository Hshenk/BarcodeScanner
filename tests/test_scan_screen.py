import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from foodbank import inventory as inv
from foodbank.inventory import Reason
from foodbank.ui import sounds
from foodbank.ui.common import LIGHT_GREEN, LIGHT_RED
from foodbank.ui import scan_screen
from foodbank.ui.scan_screen import Mode, ScanScreen

CAN_BARCODE = "036000291452"
CASE_BARCODE = "10036000291459"
UNREGISTERED_BARCODE = "4006381333931"


@pytest.fixture
def played_sounds(monkeypatch):
	"""Record sounds instead of playing them. ("info" is silent, so it isn't recorded.)"""
	played = []

	def record(kind):
		if kind in ("success", "warning", "error"):
			played.append(kind)

	monkeypatch.setattr(sounds, "play", record)
	return played


@pytest.fixture
def corn(db_conn):
	return inv.create_category(db_conn, "Canned corn", low_stock_threshold=5)


@pytest.fixture
def can(db_conn, corn):
	return inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)


@pytest.fixture
def case(db_conn, corn):
	return inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24)


@pytest.fixture
def screen(qapp, db_conn, played_sounds):
	widget = ScanScreen(db_conn)
	yield widget
	widget.close()
	widget.deleteLater()


def scan(screen, text, key=Qt.Key.Key_Return):
	"""Type text into the scan box the way a scanner does, then press Enter (or Tab)."""
	QTest.keyClicks(screen.scan_box, text)
	QTest.keyClick(screen.scan_box, key)


def table_row(screen, row):
	table = screen.recent_table
	return [table.item(row, column).text() for column in range(table.columnCount())]


# --- initial state


def test_starts_ready_in_add_mode(screen):
	assert screen.mode is Mode.ADD
	assert screen.current_reason() == Reason.DONATION
	assert screen.count == 1
	assert screen.count_label.text() == "1"
	assert not screen.minus_button.isEnabled()
	assert not screen.undo_button.isEnabled()
	assert screen.feedback_kind == "info"
	assert screen.recent_table.rowCount() == 0
	assert LIGHT_GREEN in screen.styleSheet()


def test_only_the_scan_box_can_take_focus(screen):
	focusable = [
		widget
		for widget in screen.findChildren(QWidget)
		if widget.focusPolicy() != Qt.FocusPolicy.NoFocus
	]
	assert focusable == [screen.scan_box]


# --- scanning in add mode


def test_scan_adds_one_item(screen, db_conn, corn, can, played_sounds):
	scan(screen, CAN_BARCODE)

	assert inv.get_stock(db_conn, corn.id) == 1
	assert screen.feedback_kind == "success"
	assert "Added 1 × Corn 15oz" in screen.feedback_label.text()
	assert "Canned corn: 1 in stock" in screen.feedback_label.text()
	assert played_sounds == ["success"]
	assert screen.scan_box.text() == ""
	assert table_row(screen, 0)[1:] == ["+1", "Corn 15oz", "Canned corn", "Donation"]
	assert screen.undo_button.isEnabled()


def test_tab_submits_like_enter(screen, db_conn, corn, can):
	scan(screen, CAN_BARCODE, key=Qt.Key.Key_Tab)
	assert inv.get_stock(db_conn, corn.id) == 1
	assert screen.scan_box.text() == ""


def test_scanner_whitespace_and_other_barcode_forms_work(screen, db_conn, corn, can):
	scan(screen, "  0" + CAN_BARCODE + " ")
	assert inv.get_stock(db_conn, corn.id) == 1


def test_amount_applies_to_next_scan_then_resets(screen, db_conn, corn, can):
	screen.plus_button.click()
	screen.plus_button.click()
	assert screen.count_label.text() == "3"
	assert screen.minus_button.isEnabled()

	scan(screen, CAN_BARCODE)

	assert inv.get_stock(db_conn, corn.id) == 3
	assert "Added 3 × Corn 15oz" in screen.feedback_label.text()
	assert screen.count == 1
	assert screen.count_label.text() == "1"


def test_amount_cannot_go_below_one_or_above_max(screen):
	screen.minus_button.click()
	assert screen.count == 1
	screen.set_count(5000)
	assert screen.count == 999


def test_type_amount(screen, db_conn, corn, can, monkeypatch):
	monkeypatch.setattr(screen, "_ask_for_amount", lambda: 12)
	screen.type_amount_button.click()
	assert screen.count == 12
	scan(screen, CAN_BARCODE)
	assert inv.get_stock(db_conn, corn.id) == 12


def test_type_amount_cancelled_keeps_amount(screen, monkeypatch):
	screen.set_count(4)
	monkeypatch.setattr(screen, "_ask_for_amount", lambda: None)
	screen.type_amount_button.click()
	assert screen.count == 4


def test_case_scan_mentions_total_items(screen, db_conn, corn, case):
	screen.set_count(2)
	scan(screen, CASE_BARCODE)
	assert inv.get_stock(db_conn, corn.id) == 48
	assert "Added 2 × Corn case = 48 items" in screen.feedback_label.text()


def test_feedback_shows_category_and_item_counts(screen, db_conn, corn, can):
	inv.create_product(db_conn, UNREGISTERED_BARCODE, "Store brand corn", corn.id)
	inv.add_stock(db_conn, can.id, count=5)
	scan(screen, UNREGISTERED_BARCODE)
	assert "Canned corn: 6 in stock   ·   Store brand corn: 1" in screen.feedback_label.text()


def test_linked_case_feedback_shows_the_item_inside(screen, db_conn, corn, can):
	inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	inv.remove_stock(db_conn, can.id, count=4)
	scan(screen, CASE_BARCODE)
	assert "Added 1 × Corn case = 24 items" in screen.feedback_label.text()
	assert "Canned corn: 20 in stock   ·   Corn 15oz: 20" in screen.feedback_label.text()


# --- remove mode


def test_remove_mode_switches_look_and_reasons(screen):
	screen.mode_buttons[Mode.REMOVE].click()
	assert screen.mode is Mode.REMOVE
	assert LIGHT_RED in screen.styleSheet()
	assert "REMOVING" in screen.banner.text()
	assert screen.current_reason() == Reason.DISTRIBUTED
	assert not screen.reason_rows[Mode.REMOVE].isHidden()
	assert screen.reason_rows[Mode.ADD].isHidden()


def test_scan_in_remove_mode(screen, db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=10)
	screen.mode_buttons[Mode.REMOVE].click()

	scan(screen, CAN_BARCODE)

	assert inv.get_stock(db_conn, corn.id) == 9
	assert "Removed 1 × Corn 15oz" in screen.feedback_label.text()
	assert screen.feedback_kind == "success"
	assert table_row(screen, 0)[1:] == ["-1", "Corn 15oz", "Canned corn", "Given out"]


def test_thrown_out_reason(screen, db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=10)
	screen.mode_buttons[Mode.REMOVE].click()
	screen.reason_groups[Mode.REMOVE].button(1).click()
	assert screen.current_reason() == Reason.DISCARDED

	scan(screen, CAN_BARCODE)

	assert inv.list_recent_transactions(db_conn)[0].reason == Reason.DISCARDED
	assert screen.current_reason() == Reason.DISCARDED  # reason stays chosen between scans


def test_switching_mode_resets_reason_and_amount(screen):
	screen.mode_buttons[Mode.REMOVE].click()
	screen.set_reason(Reason.DISCARDED)
	screen.set_count(6)
	screen.mode_buttons[Mode.ADD].click()
	screen.mode_buttons[Mode.REMOVE].click()
	assert screen.current_reason() == Reason.DISTRIBUTED
	assert screen.count == 1


def test_going_below_zero_is_recorded_with_a_warning(screen, db_conn, corn, can, played_sounds):
	screen.mode_buttons[Mode.REMOVE].click()
	scan(screen, CAN_BARCODE)
	assert inv.get_stock(db_conn, corn.id) == -1
	assert screen.feedback_kind == "warning"
	assert "shelf count" in screen.feedback_label.text()
	assert played_sounds == ["warning"]


# --- "Other" (misc) entries


def test_other_asks_for_a_note(screen, db_conn, corn, can, monkeypatch):
	monkeypatch.setattr(screen, "_ask_for_note", lambda: "Bought at store")
	screen.set_reason(Reason.MISC)
	scan(screen, CAN_BARCODE)
	transaction = inv.list_recent_transactions(db_conn)[0]
	assert (transaction.reason, transaction.note) == (Reason.MISC, "Bought at store")
	assert screen.feedback_kind == "success"


def test_other_without_a_note_records_nothing(screen, db_conn, corn, can, monkeypatch):
	monkeypatch.setattr(screen, "_ask_for_note", lambda: None)
	screen.set_reason(Reason.MISC)
	scan(screen, CAN_BARCODE)
	assert inv.list_recent_transactions(db_conn) == []
	assert screen.feedback_kind == "warning"
	assert "Nothing was recorded" in screen.feedback_label.text()


# --- problems


def test_unregistered_barcode_is_registered_then_recorded(screen, db_conn, played_sounds, monkeypatch):
	asked = []

	def register(code):
		asked.append(code)
		return inv.register_product(db_conn, code, "Mystery soup", "Soup")

	monkeypatch.setattr(screen, "_register_new_item", register)
	screen.set_count(2)
	scan(screen, UNREGISTERED_BARCODE)

	assert asked == [UNREGISTERED_BARCODE]
	assert "New item saved. Added 2 × Mystery soup" in screen.feedback_label.text()
	assert "Soup: 2 in stock" in screen.feedback_label.text()
	assert screen.feedback_kind == "success"
	assert played_sounds == ["warning", "success"]  # attention sound when the dialog opens, then success

	# The next scan of the same barcode is recognized without asking.
	scan(screen, UNREGISTERED_BARCODE)
	assert asked == [UNREGISTERED_BARCODE]
	assert "Added 1 × Mystery soup" in screen.feedback_label.text()


def test_cancelled_registration_records_nothing(screen, db_conn, played_sounds, monkeypatch):
	monkeypatch.setattr(screen, "_register_new_item", lambda code: None)
	scan(screen, UNREGISTERED_BARCODE)
	assert screen.feedback_kind == "warning"
	assert "still isn't registered" in screen.feedback_label.text()
	assert UNREGISTERED_BARCODE in screen.feedback_label.text()
	assert inv.list_recent_transactions(db_conn) == []


def test_registration_dialog_gets_mode_text_and_last_category(screen, db_conn, corn, can, monkeypatch):
	created = []

	class FakeDialog:
		def __init__(self, conn, code, save_text, default_category_id, parent):
			created.append({"code": code, "save_text": save_text, "default_category_id": default_category_id})
			self.product = None

		def exec(self):
			return 0

	monkeypatch.setattr(scan_screen, "NewItemDialog", FakeDialog)

	scan(screen, UNREGISTERED_BARCODE)
	assert created[-1] == {"code": UNREGISTERED_BARCODE, "save_text": "Save and add it", "default_category_id": None}

	scan(screen, CAN_BARCODE)  # a known item in "Canned corn" becomes the last-used category
	screen.mode_buttons[Mode.REMOVE].click()
	scan(screen, UNREGISTERED_BARCODE)
	assert created[-1] == {"code": UNREGISTERED_BARCODE, "save_text": "Save and remove it", "default_category_id": corn.id}


@pytest.mark.parametrize("text, message", [("12", "too short"), ("036000291453", "typo")])
def test_bad_barcode_shows_error(screen, db_conn, played_sounds, text, message):
	scan(screen, text)
	assert screen.feedback_kind == "error"
	assert message in screen.feedback_label.text()
	assert played_sounds == ["error"]
	assert inv.list_recent_transactions(db_conn) == []


def test_empty_enter_is_ignored(screen, played_sounds):
	scan(screen, "")
	scan(screen, "   ")
	assert screen.feedback_kind == "info"
	assert played_sounds == []


# --- undo


def test_undo_last_scan(screen, db_conn, corn, can, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: True)
	scan(screen, CAN_BARCODE)
	scan(screen, CAN_BARCODE)

	screen.undo_button.click()

	assert inv.get_stock(db_conn, corn.id) == 1
	assert "Undone" in screen.feedback_label.text()
	assert not screen.undo_button.isEnabled()
	row = table_row(screen, 0)
	assert row[4] == "Donation (undone)"
	assert screen.recent_table.item(0, 2).font().strikeOut()
	assert not screen.recent_table.item(1, 2).font().strikeOut()


def test_undo_asks_first_and_can_be_cancelled(screen, db_conn, corn, can, monkeypatch):
	questions = []
	monkeypatch.setattr(screen, "_confirm", lambda title, text: questions.append(text) or False)
	scan(screen, CAN_BARCODE)

	screen.undo_button.click()

	assert len(questions) == 1
	assert "Corn 15oz" in questions[0]
	assert inv.get_stock(db_conn, corn.id) == 1
	assert screen.undo_button.isEnabled()


def test_undo_does_nothing_without_a_scan(screen, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: pytest.fail("should not ask"))
	screen.undo_last()


# --- recent entries


def test_recent_entries_show_newest_first_and_limit(screen, db_conn, corn, can):
	for _ in range(20):
		inv.add_stock(db_conn, can.id)
	scan(screen, CAN_BARCODE)
	assert screen.recent_table.rowCount() == 15


def test_recent_entries_show_count_corrections(screen, db_conn, corn, can):
	inv.adjust_to_count(db_conn, corn.id, 7)
	screen.refresh_recent()
	assert table_row(screen, 0)[1:] == ["+7", "(count correction)", "Canned corn", "Count correction"]


# --- ready indicator


def test_ready_indicator_follows_scan_box_focus(screen):
	screen.scan_box.focus_changed.emit(False)
	assert "NOT READY" in screen.ready_label.text()
	screen.scan_box.focus_changed.emit(True)
	assert "Ready to scan" in screen.ready_label.text()


# --- stock_changed signal (guide 06)


@pytest.fixture
def stock_changes(screen):
	changes = []
	screen.stock_changed.connect(lambda: changes.append(True))
	return changes


def test_stock_changed_after_a_recorded_scan(screen, can, stock_changes):
	scan(screen, CAN_BARCODE)
	assert stock_changes == [True]


def test_stock_changed_after_undo(screen, can, stock_changes, monkeypatch):
	monkeypatch.setattr(screen, "_confirm", lambda title, text: True)
	scan(screen, CAN_BARCODE)
	screen.undo_last()
	assert stock_changes == [True, True]


def test_stock_not_changed_when_nothing_is_recorded(screen, can, stock_changes, monkeypatch):
	monkeypatch.setattr(screen, "_register_new_item", lambda code: None)
	monkeypatch.setattr(screen, "_confirm", lambda title, text: False)
	scan(screen, "12")
	scan(screen, UNREGISTERED_BARCODE)
	scan(screen, CAN_BARCODE)
	screen.undo_last()
	assert stock_changes == [True]
