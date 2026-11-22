import pytest

from foodbank import inventory as inv
from foodbank.inventory import InventoryError, Reason

CAN_BARCODE = "036000291452"        # UPC-A
CASE_BARCODE = "10036000291459"     # GTIN-14 case of 24
OTHER_BARCODE = "4006381333931"     # EAN-13


@pytest.fixture
def corn(db_conn):
	return inv.create_category(db_conn, "Canned corn", low_stock_threshold=30)


@pytest.fixture
def can(db_conn, corn):
	return inv.create_product(db_conn, CAN_BARCODE, "Corn 15oz", corn.id)


@pytest.fixture
def case(db_conn, corn):
	return inv.create_product(db_conn, CASE_BARCODE, "Corn 15oz (case)", corn.id, units_per_scan=24)


def archive(conn, category_id):
	"""Guide 06 adds a real archive function; until then, do it directly."""
	conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (category_id,))


# --- categories


def test_create_and_get_category(db_conn):
	created = inv.create_category(db_conn, "Peanut butter", low_stock_threshold=10)
	fetched = inv.get_category(db_conn, created.id)
	assert fetched == created
	assert fetched.name == "Peanut butter"
	assert fetched.low_stock_threshold == 10
	assert fetched.archived is False


def test_category_name_whitespace_is_cleaned_but_case_kept(db_conn):
	category = inv.create_category(db_conn, "  canned   Corn ")
	assert category.name == "canned Corn"


def test_duplicate_category_name_is_rejected_ignoring_case_and_spacing(db_conn, corn):
	with pytest.raises(InventoryError, match="already exists"):
		inv.create_category(db_conn, "  CANNED   corn")


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_blank_category_name_is_rejected(db_conn, name):
	with pytest.raises(InventoryError, match="enter a category name"):
		inv.create_category(db_conn, name)


def test_category_name_length_limit(db_conn):
	inv.create_category(db_conn, "x" * inv.MAX_NAME_LENGTH)
	with pytest.raises(InventoryError, match="too long"):
		inv.create_category(db_conn, "y" * (inv.MAX_NAME_LENGTH + 1))


def test_negative_threshold_is_rejected(db_conn):
	with pytest.raises(InventoryError, match="negative"):
		inv.create_category(db_conn, "Rice", low_stock_threshold=-1)


def test_get_missing_category_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.get_category(db_conn, 999)


def test_find_category_by_name(db_conn, corn):
	assert inv.find_category_by_name(db_conn, "canned CORN") == corn
	assert inv.find_category_by_name(db_conn, " Canned  corn ") == corn
	assert inv.find_category_by_name(db_conn, "Beans") is None


def test_list_categories_is_alphabetical_ignoring_case(db_conn):
	for name in ["rice", "Beans", "apples", "Pasta"]:
		inv.create_category(db_conn, name)
	assert [c.name for c in inv.list_categories(db_conn)] == ["apples", "Beans", "Pasta", "rice"]


def test_list_categories_hides_archived_unless_asked(db_conn, corn):
	beans = inv.create_category(db_conn, "Beans")
	archive(db_conn, beans.id)
	assert [c.name for c in inv.list_categories(db_conn)] == ["Canned corn"]
	assert [c.name for c in inv.list_categories(db_conn, include_archived=True)] == ["Beans", "Canned corn"]
	assert inv.get_category(db_conn, beans.id).archived is True


# --- products


def test_create_product_stores_normalized_barcode(db_conn, corn):
	product = inv.create_product(db_conn, f"  {CAN_BARCODE}\r\n", "  Corn   15oz ", corn.id)
	assert product.barcode == "0" + CAN_BARCODE
	assert product.name == "Corn 15oz"
	assert product.category_id == corn.id
	assert product.units_per_scan == 1
	assert product.is_custom is False
	assert inv.get_product(db_conn, product.id) == product


def test_find_product_by_either_barcode_form(db_conn, can):
	assert inv.find_product_by_barcode(db_conn, CAN_BARCODE) == can
	assert inv.find_product_by_barcode(db_conn, "0" + CAN_BARCODE) == can


def test_find_unknown_product_returns_none(db_conn, can):
	assert inv.find_product_by_barcode(db_conn, OTHER_BARCODE) is None


def test_find_product_with_invalid_barcode_raises_inventory_error(db_conn):
	with pytest.raises(InventoryError, match="typo"):
		inv.find_product_by_barcode(db_conn, "036000291453")


def test_duplicate_barcode_is_rejected_even_in_other_form(db_conn, corn, can):
	with pytest.raises(InventoryError, match="already registered"):
		inv.create_product(db_conn, "0" + CAN_BARCODE, "Another corn", corn.id)


def test_create_product_with_invalid_barcode_raises_inventory_error(db_conn, corn):
	with pytest.raises(InventoryError, match="too short"):
		inv.create_product(db_conn, "123", "Corn", corn.id)


def test_create_product_with_blank_name_is_rejected(db_conn, corn):
	with pytest.raises(InventoryError, match="enter a product name"):
		inv.create_product(db_conn, CAN_BARCODE, "  ", corn.id)


def test_units_per_scan_must_be_positive(db_conn, corn):
	with pytest.raises(InventoryError, match="at least 1"):
		inv.create_product(db_conn, CASE_BARCODE, "Case", corn.id, units_per_scan=0)


def test_create_product_in_missing_category_is_rejected(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.create_product(db_conn, CAN_BARCODE, "Corn", 999)


def test_create_product_in_archived_category_is_rejected(db_conn, corn):
	archive(db_conn, corn.id)
	with pytest.raises(InventoryError, match="archived"):
		inv.create_product(db_conn, CAN_BARCODE, "Corn", corn.id)


def test_custom_product_flag(db_conn, corn):
	product = inv.create_product(db_conn, "fb00001", "Fresh apples", corn.id, is_custom=True)
	assert product.barcode == "FB00001"
	assert product.is_custom is True


def test_get_missing_product_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.get_product(db_conn, 999)


# --- adding and removing stock


def test_add_stock_defaults_to_one_donation(db_conn, corn, can):
	t = inv.add_stock(db_conn, can.id)
	assert t.quantity == 1
	assert t.reason == Reason.DONATION
	assert t.category_id == corn.id
	assert t.category_name == "Canned corn"
	assert t.product_id == can.id
	assert t.product_name == "Corn 15oz"
	assert t.note is None
	assert t.voided is False
	assert inv.get_stock(db_conn, corn.id) == 1


def test_add_stock_count_multiplies(db_conn, corn, can):
	assert inv.add_stock(db_conn, can.id, count=12).quantity == 12
	assert inv.get_stock(db_conn, corn.id) == 12


def test_case_product_multiplies_by_units_per_scan(db_conn, corn, case):
	assert inv.add_stock(db_conn, case.id, count=3).quantity == 72
	assert inv.get_stock(db_conn, corn.id) == 72


def test_remove_stock_records_negative_quantity(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=10)
	t = inv.remove_stock(db_conn, can.id, count=4)
	assert t.quantity == -4
	assert t.reason == Reason.DISTRIBUTED
	assert inv.get_stock(db_conn, corn.id) == 6


def test_remove_case_multiplies_by_units_per_scan(db_conn, corn, can, case):
	inv.add_stock(db_conn, can.id, count=30)
	assert inv.remove_stock(db_conn, case.id).quantity == -24
	assert inv.get_stock(db_conn, corn.id) == 6


def test_discarded_reason(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=5)
	t = inv.remove_stock(db_conn, can.id, count=2, reason=Reason.DISCARDED)
	assert t.reason == Reason.DISCARDED
	assert inv.get_stock(db_conn, corn.id) == 3


def test_reason_can_be_given_as_plain_string(db_conn, can):
	assert inv.remove_stock(db_conn, can.id, reason="discarded").reason == Reason.DISCARDED


def test_unknown_reason_is_rejected(db_conn, can):
	with pytest.raises(InventoryError, match="recognized reason"):
		inv.remove_stock(db_conn, can.id, reason="stolen by raccoons")


@pytest.mark.parametrize("reason", [Reason.DISTRIBUTED, Reason.DISCARDED, Reason.ADJUSTMENT])
def test_add_stock_rejects_outgoing_and_adjustment_reasons(db_conn, can, reason):
	with pytest.raises(InventoryError, match="adding"):
		inv.add_stock(db_conn, can.id, reason=reason)


@pytest.mark.parametrize("reason", [Reason.DONATION, Reason.ADJUSTMENT])
def test_remove_stock_rejects_incoming_and_adjustment_reasons(db_conn, can, reason):
	with pytest.raises(InventoryError, match="removing"):
		inv.remove_stock(db_conn, can.id, reason=reason)


@pytest.mark.parametrize("count", [0, -1])
def test_count_must_be_at_least_one(db_conn, can, count):
	with pytest.raises(InventoryError, match="at least 1"):
		inv.add_stock(db_conn, can.id, count=count)
	with pytest.raises(InventoryError, match="at least 1"):
		inv.remove_stock(db_conn, can.id, count=count)


def test_misc_requires_a_note(db_conn, can):
	with pytest.raises(InventoryError, match="note"):
		inv.add_stock(db_conn, can.id, reason=Reason.MISC)
	with pytest.raises(InventoryError, match="note"):
		inv.remove_stock(db_conn, can.id, reason=Reason.MISC, note="   ")


def test_misc_works_in_both_directions_with_a_note(db_conn, corn, can):
	added = inv.add_stock(db_conn, can.id, count=5, reason=Reason.MISC, note="Bought at store")
	removed = inv.remove_stock(db_conn, can.id, count=2, reason=Reason.MISC, note="Sent to church pantry")
	assert (added.quantity, added.note) == (5, "Bought at store")
	assert (removed.quantity, removed.note) == (-2, "Sent to church pantry")
	assert inv.get_stock(db_conn, corn.id) == 3


def test_notes_are_trimmed_and_blank_notes_become_none(db_conn, can):
	assert inv.add_stock(db_conn, can.id, note="  from the Smiths  ").note == "from the Smiths"
	assert inv.add_stock(db_conn, can.id, note="   ").note is None


def test_note_length_limit(db_conn, can):
	with pytest.raises(InventoryError, match="too long"):
		inv.add_stock(db_conn, can.id, note="x" * (inv.MAX_NOTE_LENGTH + 1))


def test_stock_can_go_negative(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=2)
	inv.remove_stock(db_conn, can.id, count=5)
	assert inv.get_stock(db_conn, corn.id) == -3


def test_movement_for_missing_product_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.add_stock(db_conn, 999)


def test_rejected_movement_writes_nothing(db_conn, can):
	with pytest.raises(InventoryError):
		inv.add_stock(db_conn, can.id, reason=Reason.MISC)
	assert inv.list_recent_transactions(db_conn) == []


def test_stock_is_per_category(db_conn, corn, can):
	beans = inv.create_category(db_conn, "Beans")
	bean_can = inv.create_product(db_conn, OTHER_BARCODE, "Black beans", beans.id)
	inv.add_stock(db_conn, can.id, count=3)
	inv.add_stock(db_conn, bean_can.id, count=7)
	assert inv.get_stock(db_conn, corn.id) == 3
	assert inv.get_stock(db_conn, beans.id) == 7


# --- undo (voiding)


def test_void_removes_entry_from_stock_but_keeps_history(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=10)
	removal = inv.remove_stock(db_conn, can.id, count=4)

	voided = inv.void_transaction(db_conn, removal.id)

	assert voided.voided is True
	assert voided.quantity == -4
	assert inv.get_stock(db_conn, corn.id) == 10
	assert inv.get_transaction(db_conn, removal.id).voided is True


def test_void_twice_is_rejected(db_conn, can):
	t = inv.add_stock(db_conn, can.id)
	inv.void_transaction(db_conn, t.id)
	with pytest.raises(InventoryError, match="already been undone"):
		inv.void_transaction(db_conn, t.id)


def test_void_missing_entry_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.void_transaction(db_conn, 999)


# --- shelf-count adjustments


def test_adjust_up(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=24)
	t = inv.adjust_to_count(db_conn, corn.id, 31, note="Shelf count")
	assert t.quantity == 7
	assert t.reason == Reason.ADJUSTMENT
	assert t.product_id is None
	assert t.product_name is None
	assert t.note == "Shelf count"
	assert inv.get_stock(db_conn, corn.id) == 31


def test_adjust_down(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=24)
	assert inv.adjust_to_count(db_conn, corn.id, 20).quantity == -4
	assert inv.get_stock(db_conn, corn.id) == 20


def test_adjust_from_negative_stock(db_conn, corn, can):
	inv.remove_stock(db_conn, can.id, count=3)
	assert inv.adjust_to_count(db_conn, corn.id, 10).quantity == 13
	assert inv.get_stock(db_conn, corn.id) == 10


def test_adjust_to_zero(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=5)
	assert inv.adjust_to_count(db_conn, corn.id, 0).quantity == -5
	assert inv.get_stock(db_conn, corn.id) == 0


def test_adjust_when_count_is_already_right_records_nothing(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=5)
	assert inv.adjust_to_count(db_conn, corn.id, 5) is None
	assert len(inv.list_recent_transactions(db_conn)) == 1


def test_adjust_ignores_voided_entries(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=5)
	mistake = inv.add_stock(db_conn, can.id, count=100)
	inv.void_transaction(db_conn, mistake.id)
	assert inv.adjust_to_count(db_conn, corn.id, 8).quantity == 3


def test_negative_shelf_count_is_rejected(db_conn, corn):
	with pytest.raises(InventoryError, match="negative"):
		inv.adjust_to_count(db_conn, corn.id, -1)


def test_adjust_missing_category_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.adjust_to_count(db_conn, 999, 5)


# --- stock levels


def test_stock_levels_list_every_category_alphabetically(db_conn, corn, can):
	inv.create_category(db_conn, "beans")
	inv.add_stock(db_conn, can.id, count=40)
	levels = inv.list_stock_levels(db_conn)
	assert [(level.name, level.quantity) for level in levels] == [("beans", 0), ("Canned corn", 40)]


def test_stock_levels_include_categories_whose_only_transactions_are_voided(db_conn, corn, can):
	t = inv.add_stock(db_conn, can.id, count=5)
	inv.void_transaction(db_conn, t.id)
	levels = inv.list_stock_levels(db_conn)
	assert [(level.name, level.quantity) for level in levels] == [("Canned corn", 0)]


def test_stock_levels_hide_archived_unless_asked(db_conn, corn):
	beans = inv.create_category(db_conn, "Beans")
	archive(db_conn, beans.id)
	assert [level.name for level in inv.list_stock_levels(db_conn)] == ["Canned corn"]
	assert [level.name for level in inv.list_stock_levels(db_conn, include_archived=True)] == ["Beans", "Canned corn"]


@pytest.mark.parametrize(
	"threshold, quantity, expected_low",
	[
		(30, 31, False),
		(30, 30, True),
		(30, 5, True),
		(30, -2, True),
		(0, 0, False),   # threshold 0 means "never warn"
		(0, -5, False),
	],
)
def test_is_low(threshold, quantity, expected_low):
	level = inv.StockLevel(category_id=1, name="x", low_stock_threshold=threshold, quantity=quantity)
	assert level.is_low is expected_low


# --- recent transactions


def test_recent_transactions_newest_first_with_limit(db_conn, can):
	first = inv.add_stock(db_conn, can.id, count=1)
	second = inv.add_stock(db_conn, can.id, count=2)
	third = inv.remove_stock(db_conn, can.id, count=1)

	assert [t.id for t in inv.list_recent_transactions(db_conn)] == [third.id, second.id, first.id]
	assert [t.id for t in inv.list_recent_transactions(db_conn, limit=2)] == [third.id, second.id]


def test_recent_transactions_include_voided_entries(db_conn, can):
	t = inv.add_stock(db_conn, can.id)
	inv.void_transaction(db_conn, t.id)
	assert [entry.voided for entry in inv.list_recent_transactions(db_conn)] == [True]


# --- dataclasses are read-only


def test_returned_objects_are_frozen(db_conn, corn):
	with pytest.raises(AttributeError):
		corn.name = "Something else"


# --- registering new items (guide 05)


def test_register_product_in_existing_category_ignoring_case(db_conn, corn):
	product = inv.register_product(db_conn, CAN_BARCODE, "Corn 15oz", "  CANNED  corn ")
	assert product.category_id == corn.id
	assert len(inv.list_categories(db_conn)) == 1


def test_register_product_creates_missing_category(db_conn):
	product = inv.register_product(db_conn, CAN_BARCODE, "Corn 15oz", "  Canned   veg ")
	category = inv.get_category(db_conn, product.category_id)
	assert category.name == "Canned veg"
	assert category.low_stock_threshold == 0


def test_register_case_product(db_conn, corn):
	product = inv.register_product(db_conn, CASE_BARCODE, "Corn case", "Canned corn", units_per_scan=24)
	assert product.units_per_scan == 24
	assert product.barcode == CASE_BARCODE


def test_register_custom_code_is_marked_custom(db_conn):
	assert inv.register_product(db_conn, "fb00007", "Apples", "Produce").is_custom is True
	assert inv.register_product(db_conn, CAN_BARCODE, "Corn", "Produce").is_custom is False


@pytest.mark.parametrize(
	"barcode, name, message",
	[
		(CAN_BARCODE, "   ", "enter a product name"),
		("123", "Corn", "too short"),
		(CAN_BARCODE, "Corn", "already registered"),
	],
)
def test_failed_registration_does_not_leave_a_new_category_behind(db_conn, corn, can, barcode, name, message):
	with pytest.raises(InventoryError, match=message):
		inv.register_product(db_conn, barcode, name, "Brand new category")
	assert [c.name for c in inv.list_categories(db_conn)] == ["Canned corn"]


def test_register_with_blank_category_is_rejected(db_conn):
	with pytest.raises(InventoryError, match="enter a category name"):
		inv.register_product(db_conn, CAN_BARCODE, "Corn", "  ")
	assert inv.find_product_by_barcode(db_conn, CAN_BARCODE) is None


# --- category management (guide 06)


def test_set_low_stock_threshold(db_conn, corn):
	assert inv.set_low_stock_threshold(db_conn, corn.id, 12).low_stock_threshold == 12
	assert inv.set_low_stock_threshold(db_conn, corn.id, 0).low_stock_threshold == 0


def test_negative_threshold_update_is_rejected(db_conn, corn):
	with pytest.raises(InventoryError, match="negative"):
		inv.set_low_stock_threshold(db_conn, corn.id, -1)
	assert inv.get_category(db_conn, corn.id).low_stock_threshold == 30


def test_threshold_for_missing_category_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.set_low_stock_threshold(db_conn, 999, 5)


def test_rename_category(db_conn, corn):
	assert inv.rename_category(db_conn, corn.id, "  Corn,   canned ").name == "Corn, canned"


def test_rename_category_to_change_only_capitalization(db_conn, corn):
	assert inv.rename_category(db_conn, corn.id, "CANNED CORN").name == "CANNED CORN"


def test_rename_to_another_categorys_name_suggests_merge(db_conn, corn):
	inv.create_category(db_conn, "Beans")
	with pytest.raises(InventoryError, match="use Merge"):
		inv.rename_category(db_conn, corn.id, "beans")
	assert inv.get_category(db_conn, corn.id).name == "Canned corn"


def test_rename_to_blank_is_rejected(db_conn, corn):
	with pytest.raises(InventoryError, match="enter a category name"):
		inv.rename_category(db_conn, corn.id, "   ")


def test_archive_and_restore_empty_category(db_conn, corn):
	assert inv.archive_category(db_conn, corn.id).archived is True
	assert inv.list_categories(db_conn) == []
	assert inv.restore_category(db_conn, corn.id).archived is False
	assert [c.name for c in inv.list_categories(db_conn)] == ["Canned corn"]


@pytest.mark.parametrize("quantity", [5, -2])
def test_archive_with_stock_left_is_refused(db_conn, corn, can, quantity):
	inv.adjust_to_count(db_conn, corn.id, 0)
	if quantity > 0:
		inv.add_stock(db_conn, can.id, count=quantity)
	else:
		inv.remove_stock(db_conn, can.id, count=-quantity)
	with pytest.raises(InventoryError, match=f"still shows {quantity} in stock"):
		inv.archive_category(db_conn, corn.id)
	assert inv.get_category(db_conn, corn.id).archived is False


def test_archive_after_counting_down_to_zero(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=5)
	inv.adjust_to_count(db_conn, corn.id, 0)
	assert inv.archive_category(db_conn, corn.id).archived is True


def test_scanning_an_item_restores_its_archived_category(db_conn, corn, can):
	inv.archive_category(db_conn, corn.id)
	inv.add_stock(db_conn, can.id, count=2)
	assert inv.get_category(db_conn, corn.id).archived is False
	assert [level.name for level in inv.list_stock_levels(db_conn)] == ["Canned corn"]


def test_failed_scan_does_not_restore_archived_category(db_conn, corn, can):
	inv.archive_category(db_conn, corn.id)
	with pytest.raises(InventoryError):
		inv.add_stock(db_conn, can.id, reason=Reason.MISC)  # no note
	assert inv.get_category(db_conn, corn.id).archived is True


def test_registering_under_archived_name_restores_it(db_conn, corn):
	inv.archive_category(db_conn, corn.id)
	product = inv.register_product(db_conn, CAN_BARCODE, "Corn 15oz", "canned corn")
	assert product.category_id == corn.id
	assert inv.get_category(db_conn, corn.id).archived is False


def test_stock_levels_report_archived_flag(db_conn, corn):
	beans = inv.create_category(db_conn, "Beans")
	inv.archive_category(db_conn, beans.id)
	levels = {level.name: level.archived for level in inv.list_stock_levels(db_conn, include_archived=True)}
	assert levels == {"Beans": True, "Canned corn": False}


def test_merge_moves_items_history_and_stock(db_conn, corn, can):
	duplicate = inv.create_category(db_conn, "Corn (canned)")
	other_can = inv.create_product(db_conn, OTHER_BARCODE, "Store brand corn", duplicate.id)
	inv.add_stock(db_conn, can.id, count=10)
	inv.add_stock(db_conn, other_can.id, count=4)
	voided = inv.add_stock(db_conn, other_can.id, count=100)
	inv.void_transaction(db_conn, voided.id)

	merged = inv.merge_categories(db_conn, duplicate.id, corn.id)

	assert merged.id == corn.id
	assert merged.low_stock_threshold == 30  # the target keeps its own settings
	assert inv.get_stock(db_conn, corn.id) == 14
	assert inv.get_product(db_conn, other_can.id).category_id == corn.id
	assert {t.category_name for t in inv.list_recent_transactions(db_conn)} == {"Canned corn"}
	assert inv.get_transaction(db_conn, voided.id).voided is True
	assert [c.name for c in inv.list_categories(db_conn, include_archived=True)] == ["Canned corn"]
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.get_category(db_conn, duplicate.id)


def test_merge_frees_the_old_name(db_conn, corn):
	duplicate = inv.create_category(db_conn, "Corn")
	inv.merge_categories(db_conn, duplicate.id, corn.id)
	assert inv.create_category(db_conn, "Corn").name == "Corn"


def test_merge_into_archived_category_restores_it(db_conn, corn, can):
	beans = inv.create_category(db_conn, "Beans")
	inv.archive_category(db_conn, beans.id)
	inv.add_stock(db_conn, can.id, count=3)
	merged = inv.merge_categories(db_conn, corn.id, beans.id)
	assert merged.archived is False
	assert inv.get_stock(db_conn, beans.id) == 3


def test_merge_into_itself_is_rejected(db_conn, corn):
	with pytest.raises(InventoryError, match="itself"):
		inv.merge_categories(db_conn, corn.id, corn.id)


@pytest.mark.parametrize("which", ["source", "target"])
def test_merge_with_missing_category_raises(db_conn, corn, which):
	ids = (999, corn.id) if which == "source" else (corn.id, 999)
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.merge_categories(db_conn, *ids)
	assert inv.get_category(db_conn, corn.id) == corn


# --- linked cases and item stock (guide 07a)

HALF_CASE_BARCODE = "20036000291456"


@pytest.fixture
def linked_case(db_conn, corn, can):
	"""A case of 24 cans, linked to the single can."""
	return inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)


def test_linked_case_points_at_its_item(db_conn, can, linked_case):
	assert linked_case.contains_product_id == can.id
	assert linked_case.item_id == can.id
	assert can.contains_product_id is None
	assert can.item_id == can.id
	assert inv.get_product(db_conn, linked_case.id) == linked_case


def test_case_cannot_hold_a_missing_item(db_conn, corn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.create_product(db_conn, CASE_BARCODE, "Corn case", corn.id, units_per_scan=24, contains_product_id=999)


def test_case_cannot_hold_another_case(db_conn, corn, linked_case):
	with pytest.raises(InventoryError, match="itself a case"):
		inv.create_product(db_conn, OTHER_BARCODE, "Pallet", corn.id, units_per_scan=240, contains_product_id=linked_case.id)


def test_case_must_share_its_items_category(db_conn, can):
	beans = inv.create_category(db_conn, "Beans")
	with pytest.raises(InventoryError, match="same category"):
		inv.create_product(db_conn, CASE_BARCODE, "Corn case", beans.id, units_per_scan=24, contains_product_id=can.id)


def test_register_linked_case_uses_the_items_category(db_conn, corn, can):
	case = inv.register_product(db_conn, CASE_BARCODE, "Corn case", "  ", units_per_scan=24, contains_product_id=can.id)
	assert case.category_id == corn.id
	assert case.contains_product_id == can.id
	assert [c.name for c in inv.list_categories(db_conn)] == ["Canned corn"]


def test_register_linked_case_ignores_a_typed_category_name(db_conn, corn, can):
	case = inv.register_product(db_conn, CASE_BARCODE, "Corn case", "Something else", 24, can.id)
	assert case.category_id == corn.id
	assert inv.find_category_by_name(db_conn, "Something else") is None


def test_register_linked_case_restores_an_archived_category(db_conn, corn, can):
	inv.archive_category(db_conn, corn.id)
	inv.register_product(db_conn, CASE_BARCODE, "Corn case", "", 24, can.id)
	assert inv.get_category(db_conn, corn.id).archived is False


def test_register_case_with_missing_item_creates_nothing(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.register_product(db_conn, CASE_BARCODE, "Corn case", "New category", 24, 999)
	assert inv.list_categories(db_conn, include_archived=True) == []


def test_case_and_single_scans_add_up_on_the_item(db_conn, corn, can, linked_case):
	inv.add_stock(db_conn, linked_case.id)  # +24
	inv.remove_stock(db_conn, can.id, count=5)  # -5
	assert inv.get_item_stock(db_conn, can.id) == 19
	assert inv.get_item_stock(db_conn, linked_case.id) == 19  # asking via the case gives the item's stock
	assert inv.get_stock(db_conn, corn.id) == 19


def test_case_scans_are_still_recorded_against_the_case(db_conn, linked_case):
	t = inv.add_stock(db_conn, linked_case.id)
	assert (t.product_id, t.product_name, t.quantity) == (linked_case.id, "Corn case", 24)


def test_item_stock_ignores_voided_entries(db_conn, can, linked_case):
	inv.add_stock(db_conn, can.id, count=3)
	mistake = inv.add_stock(db_conn, linked_case.id)
	inv.void_transaction(db_conn, mistake.id)
	assert inv.get_item_stock(db_conn, can.id) == 3


def test_item_stock_ignores_whole_category_corrections(db_conn, corn, can):
	inv.add_stock(db_conn, can.id, count=10)
	inv.adjust_to_count(db_conn, corn.id, 7)
	assert inv.get_item_stock(db_conn, can.id) == 10
	assert inv.get_stock(db_conn, corn.id) == 7


def test_unlinked_case_counts_as_its_own_item(db_conn, can, case):
	inv.add_stock(db_conn, case.id)
	inv.remove_stock(db_conn, can.id, count=24)
	assert inv.get_item_stock(db_conn, case.id) == 24
	assert inv.get_item_stock(db_conn, can.id) == -24


def test_list_item_stock(db_conn, corn, can, linked_case):
	beans = inv.create_category(db_conn, "Beans")
	inv.create_product(db_conn, OTHER_BARCODE, "black beans", beans.id)
	inv.add_stock(db_conn, linked_case.id, count=2)

	items = inv.list_item_stock(db_conn)

	# Alphabetical ignoring case; the linked case isn't listed on its own.
	assert [(i.name, i.category_name, i.quantity, i.case_sizes) for i in items] == [
		("black beans", "Beans", 0, ""),
		("Corn 15oz", "Canned corn", 48, "24"),
	]
	assert items[1].product_id == can.id
	assert items[1].barcode == "0" + CAN_BARCODE
	assert items[1].archived is False


def test_list_item_stock_shows_several_case_sizes(db_conn, corn, can, linked_case):
	inv.create_product(db_conn, HALF_CASE_BARCODE, "Corn half case", corn.id, units_per_scan=12, contains_product_id=can.id)
	sizes = inv.list_item_stock(db_conn)[0].case_sizes
	assert sorted(sizes.split(", ")) == ["12", "24"]


def test_list_item_stock_includes_unlinked_cases(db_conn, can, case):
	assert [i.name for i in inv.list_item_stock(db_conn)] == ["Corn 15oz", "Corn 15oz (case)"]


def test_list_item_stock_hides_archived_categories_unless_asked(db_conn, corn, can):
	inv.archive_category(db_conn, corn.id)
	assert inv.list_item_stock(db_conn) == []
	items = inv.list_item_stock(db_conn, include_archived=True)
	assert [(i.name, i.archived) for i in items] == [("Corn 15oz", True)]


def test_list_category_corrections(db_conn, corn, can):
	beans = inv.create_category(db_conn, "Beans")
	pasta = inv.create_category(db_conn, "Pasta")
	inv.add_stock(db_conn, can.id, count=10)
	inv.adjust_to_count(db_conn, corn.id, 7)  # -3
	inv.adjust_to_count(db_conn, beans.id, 5)  # +5
	inv.adjust_to_count(db_conn, beans.id, 9)  # +4 more
	inv.adjust_to_count(db_conn, pasta.id, 2)  # +2, then...
	inv.adjust_to_count(db_conn, pasta.id, 0)  # -2: nets to zero, so it's left out
	voided = inv.adjust_to_count(db_conn, corn.id, 100)
	inv.void_transaction(db_conn, voided.id)
	assert inv.list_category_corrections(db_conn) == {corn.id: -3, beans.id: 9}


def test_category_stock_equals_items_plus_corrections(db_conn, corn, can, linked_case):
	other = inv.create_product(db_conn, OTHER_BARCODE, "Store brand corn", corn.id)
	inv.add_stock(db_conn, linked_case.id, count=2)
	inv.remove_stock(db_conn, can.id, count=7)
	inv.add_stock(db_conn, other.id, count=5)
	inv.adjust_to_count(db_conn, corn.id, 40)
	inv.adjust_item_to_count(db_conn, other.id, 2)
	inv.remove_stock(db_conn, other.id, count=4)

	items_total = sum(i.quantity for i in inv.list_item_stock(db_conn) if i.category_id == corn.id)
	corrections = inv.list_category_corrections(db_conn).get(corn.id, 0)
	assert items_total + corrections == inv.get_stock(db_conn, corn.id)


def test_adjust_item_to_count(db_conn, corn, can, linked_case):
	inv.add_stock(db_conn, linked_case.id)  # 24
	t = inv.adjust_item_to_count(db_conn, can.id, 30, note="Shelf count")
	assert (t.quantity, t.reason, t.product_id, t.note) == (6, Reason.ADJUSTMENT, can.id, "Shelf count")
	assert inv.get_item_stock(db_conn, can.id) == 30
	assert inv.get_stock(db_conn, corn.id) == 30
	assert inv.list_category_corrections(db_conn) == {}  # tied to the item, not the whole category


def test_adjust_item_down_and_via_its_case(db_conn, can, linked_case):
	inv.add_stock(db_conn, can.id, count=10)
	t = inv.adjust_item_to_count(db_conn, linked_case.id, 4)
	assert (t.quantity, t.product_id) == (-6, can.id)  # recorded against the item, not the case
	assert inv.get_item_stock(db_conn, can.id) == 4


def test_adjust_item_when_already_right(db_conn, can):
	inv.add_stock(db_conn, can.id, count=3)
	assert inv.adjust_item_to_count(db_conn, can.id, 3) is None
	assert len(inv.list_recent_transactions(db_conn)) == 1


def test_adjust_item_rejects_negative_and_missing(db_conn, can):
	with pytest.raises(InventoryError, match="negative"):
		inv.adjust_item_to_count(db_conn, can.id, -1)
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.adjust_item_to_count(db_conn, 999, 5)


def test_list_case_targets(db_conn, corn, can, linked_case):
	inv.create_product(db_conn, HALF_CASE_BARCODE, "Corn half case (unlinked)", corn.id, units_per_scan=12)
	beans = inv.create_category(db_conn, "Beans")
	inv.create_product(db_conn, OTHER_BARCODE, "black beans", beans.id)
	gone = inv.create_category(db_conn, "Old stuff")
	inv.create_product(db_conn, "00012345678905", "Discontinued", gone.id)
	inv.archive_category(db_conn, gone.id)
	# Single items only (no linked or unlinked cases, nothing archived), alphabetical ignoring case.
	assert [p.name for p in inv.list_case_targets(db_conn)] == ["black beans", "Corn 15oz"]


def test_merging_categories_keeps_case_links(db_conn, corn, can, linked_case):
	duplicate = inv.create_category(db_conn, "Corn")
	inv.merge_categories(db_conn, corn.id, duplicate.id)
	assert inv.get_product(db_conn, linked_case.id).contains_product_id == can.id
	inv.add_stock(db_conn, linked_case.id)
	assert inv.get_item_stock(db_conn, can.id) == 24


# --- bringing back undone entries (guide 07b)


def test_restore_transaction(db_conn, corn, can):
	t = inv.add_stock(db_conn, can.id, count=5)
	inv.void_transaction(db_conn, t.id)
	restored = inv.restore_transaction(db_conn, t.id)
	assert restored.voided is False
	assert inv.get_stock(db_conn, corn.id) == 5


def test_restore_entry_that_was_not_undone_is_rejected(db_conn, can):
	t = inv.add_stock(db_conn, can.id)
	with pytest.raises(InventoryError, match="hasn't been undone"):
		inv.restore_transaction(db_conn, t.id)


def test_restore_missing_entry_raises(db_conn):
	with pytest.raises(InventoryError, match="doesn't exist"):
		inv.restore_transaction(db_conn, 999)


# --- history queries (guide 07b)


def set_timestamp(conn, transaction, timestamp):
	conn.execute("UPDATE transactions SET timestamp = ? WHERE id = ?", (timestamp, transaction.id))


@pytest.fixture
def history(db_conn, corn, can, linked_case):
	"""A small mixed history across two categories and several dates.

	(newest first)  #6 beans  -2 distributed  2026-11-09   "for the Garcia family" note
	                #5 corn   adjustment +1   2026-11-09   (whole category)
	                #4 can    -3 discarded    2026-11-08   (undone)
	                #3 can    -4 distributed  2026-11-01
	                #2 case   +24 donation    2026-10-15
	                #1 beans  +10 donation    2025-12-24   "Christmas drive"
	"""
	beans = inv.create_category(db_conn, "Beans")
	black = inv.create_product(db_conn, OTHER_BARCODE, "Black beans", beans.id)
	entries = [
		(inv.add_stock(db_conn, black.id, count=10, note="Christmas drive"), "2025-12-24 10:00:00"),
		(inv.add_stock(db_conn, linked_case.id), "2026-10-15 09:30:00"),
		(inv.remove_stock(db_conn, can.id, count=4), "2026-11-01 13:00:00"),
		(inv.remove_stock(db_conn, can.id, count=3, reason=Reason.DISCARDED), "2026-11-08 16:45:00"),
	]
	inv.void_transaction(db_conn, entries[3][0].id)
	entries.append((inv.adjust_to_count(db_conn, corn.id, 21), "2026-11-09 08:00:00"))  # 20 -> 21
	entries.append((inv.remove_stock(db_conn, black.id, count=2, note="for the Garcia family"), "2026-11-09 11:15:00"))
	for transaction, timestamp in entries:
		set_timestamp(db_conn, transaction, timestamp)
	return {"beans": beans, "black": black, "ids": [t.id for t, _ in entries]}


def ids(transactions):
	return [t.id for t in transactions]


def test_list_transactions_newest_first(db_conn, history):
	assert ids(inv.list_transactions(db_conn)) == history["ids"][::-1]


def test_list_transactions_limit(db_conn, history):
	assert ids(inv.list_transactions(db_conn, limit=2)) == history["ids"][:-3:-1]


@pytest.mark.parametrize(
	"filters, expected_positions",
	[
		(inv.TransactionFilter(since="2026-11-08"), [6, 5, 4]),
		(inv.TransactionFilter(since="2026-11-09"), [6, 5]),
		(inv.TransactionFilter(reason=Reason.DONATION), [2, 1]),
		(inv.TransactionFilter(reason="distributed"), [6, 3]),
		(inv.TransactionFilter(include_voided=False), [6, 5, 3, 2, 1]),
		(inv.TransactionFilter(search="CHRISTMAS"), [1]),  # note text, any case
		(inv.TransactionFilter(search="black"), [6, 1]),  # item name
		(inv.TransactionFilter(search="canned"), [5, 4, 3, 2]),  # category name, including the correction
		(inv.TransactionFilter(search="  garcia "), [6]),
		(inv.TransactionFilter(search="50%"), []),  # % is matched literally, not as a wildcard
		(inv.TransactionFilter(since="2026-11-01", reason=Reason.DISTRIBUTED, include_voided=False), [6, 3]),
	],
)
def test_list_transactions_filters(db_conn, history, filters, expected_positions):
	expected = [history["ids"][position - 1] for position in expected_positions]
	assert ids(inv.list_transactions(db_conn, filters)) == expected


def test_filter_by_category(db_conn, history):
	beans_only = inv.TransactionFilter(category_id=history["beans"].id)
	assert ids(inv.list_transactions(db_conn, beans_only)) == [history["ids"][5], history["ids"][0]]


def test_filter_by_item_includes_its_linked_cases_and_item_corrections(db_conn, history, can):
	correction = inv.adjust_item_to_count(db_conn, can.id, 30)
	item_only = inv.TransactionFilter(item_id=can.id)
	expected = [correction.id, history["ids"][3], history["ids"][2], history["ids"][1]]
	assert ids(inv.list_transactions(db_conn, item_only)) == expected  # not the whole-category correction


def test_summarize_transactions(db_conn, history):
	summary = inv.summarize_transactions(db_conn)
	assert summary == inv.TransactionSummary(count=6, added=35, removed=6)  # +10 +24 +1; -4 -2 (the -3 is undone)


def test_summarize_with_filters(db_conn, history):
	assert inv.summarize_transactions(db_conn, inv.TransactionFilter(since="2026-11-08")) == inv.TransactionSummary(3, 1, 2)
	assert inv.summarize_transactions(db_conn, inv.TransactionFilter(include_voided=False)).count == 5
	assert inv.summarize_transactions(db_conn, inv.TransactionFilter(search="nothing like this")) == inv.TransactionSummary(0, 0, 0)


# --- editing registered items (guide 07b)


def edit(conn, product, **changes):
	"""update_product() with every field defaulting to its current value."""
	current = inv.get_product(conn, product.id)
	fields = {
		"name": current.name,
		"category_name": inv.get_category(conn, current.category_id).name,
		"units_per_scan": current.units_per_scan,
		"contains_product_id": current.contains_product_id,
	}
	fields.update(changes)
	return inv.update_product(conn, product.id, **fields)


def test_list_linked_products(db_conn, corn, can, linked_case):
	half = inv.create_product(db_conn, HALF_CASE_BARCODE, "a half case", corn.id, units_per_scan=12, contains_product_id=can.id)
	assert inv.list_linked_products(db_conn, can.id) == [half, linked_case]
	assert inv.list_linked_products(db_conn, linked_case.id) == []


def test_rename_product(db_conn, can):
	assert edit(db_conn, can, name="  Sweet   corn ").name == "Sweet corn"


def test_rename_to_blank_is_rejected(db_conn, can):
	with pytest.raises(InventoryError, match="enter a product name"):
		edit(db_conn, can, name="  ")


def test_change_units_per_scan_only_affects_future_scans(db_conn, corn, case):
	inv.add_stock(db_conn, case.id)  # +24
	edit(db_conn, case, units_per_scan=12)
	inv.add_stock(db_conn, case.id)  # +12
	assert inv.get_stock(db_conn, corn.id) == 36


def test_units_per_scan_must_be_positive_when_editing(db_conn, can):
	with pytest.raises(InventoryError, match="at least 1"):
		edit(db_conn, can, units_per_scan=0)


def test_move_item_takes_history_and_linked_cases_along(db_conn, corn, can, linked_case):
	beans = inv.create_category(db_conn, "Beans")
	inv.add_stock(db_conn, linked_case.id)  # +24
	inv.remove_stock(db_conn, can.id, count=4)
	inv.adjust_to_count(db_conn, corn.id, 19)  # 20 -> 19: a whole-category correction of -1, which stays in corn

	moved = edit(db_conn, can, category_name="beans")

	assert moved.category_id == beans.id
	assert inv.get_product(db_conn, linked_case.id).category_id == beans.id
	assert inv.get_stock(db_conn, beans.id) == 20
	assert inv.get_stock(db_conn, corn.id) == -1
	assert inv.list_category_corrections(db_conn) == {corn.id: -1}
	for t in inv.list_recent_transactions(db_conn):
		if t.product_id is not None:
			assert t.category_id == beans.id  # every entry still matches its product's category


def test_move_to_a_new_category_creates_it(db_conn, can):
	moved = edit(db_conn, can, category_name="Canned vegetables")
	assert inv.get_category(db_conn, moved.category_id).name == "Canned vegetables"


def test_move_to_an_archived_category_restores_it(db_conn, can):
	old = inv.create_category(db_conn, "Old")
	inv.archive_category(db_conn, old.id)
	edit(db_conn, can, category_name="old")
	assert inv.get_category(db_conn, old.id).archived is False


def test_move_to_blank_category_is_rejected(db_conn, can):
	with pytest.raises(InventoryError, match="enter a category name"):
		edit(db_conn, can, category_name=" ")


def test_link_an_unlinked_case_counts_its_past_scans_toward_the_item(db_conn, can, case):
	inv.add_stock(db_conn, case.id)  # +24 recorded while unlinked
	inv.remove_stock(db_conn, can.id, count=5)
	assert inv.get_item_stock(db_conn, can.id) == -5

	edit(db_conn, case, contains_product_id=can.id)

	assert inv.get_item_stock(db_conn, can.id) == 19
	assert [i.name for i in inv.list_item_stock(db_conn)] == ["Corn 15oz"]


def test_link_moves_the_barcode_and_its_history_to_the_items_category(db_conn, corn, can):
	beans = inv.create_category(db_conn, "Beans")
	stray = inv.create_product(db_conn, OTHER_BARCODE, "Corn (mis-filed)", beans.id)
	inv.add_stock(db_conn, stray.id, count=3)

	linked = edit(db_conn, stray, contains_product_id=can.id, category_name="ignored")

	assert linked.category_id == corn.id
	assert inv.get_stock(db_conn, corn.id) == 3
	assert inv.get_stock(db_conn, beans.id) == 0
	assert inv.find_category_by_name(db_conn, "ignored") is None


def test_second_barcode_for_the_same_item(db_conn, corn, can):
	other = inv.create_product(db_conn, OTHER_BARCODE, "Corn, new packaging", corn.id)
	edit(db_conn, other, contains_product_id=can.id)  # 1 per scan
	inv.add_stock(db_conn, can.id, count=2)
	inv.add_stock(db_conn, other.id, count=3)
	assert inv.get_item_stock(db_conn, can.id) == 5


def test_unlink_a_case(db_conn, can, linked_case):
	inv.add_stock(db_conn, linked_case.id)
	unlinked = edit(db_conn, linked_case, contains_product_id=None)
	assert unlinked.contains_product_id is None
	assert inv.get_item_stock(db_conn, linked_case.id) == 24
	assert inv.get_item_stock(db_conn, can.id) == 0


def test_cannot_link_to_itself(db_conn, can):
	with pytest.raises(InventoryError, match="toward itself"):
		edit(db_conn, can, contains_product_id=can.id)


def test_cannot_link_an_item_that_others_count_toward(db_conn, corn, can, linked_case):
	other = inv.create_product(db_conn, OTHER_BARCODE, "Other corn", corn.id)
	with pytest.raises(InventoryError, match="Other barcodes count toward"):
		edit(db_conn, can, contains_product_id=other.id)


def test_cannot_link_to_a_linked_barcode(db_conn, corn, linked_case):
	other = inv.create_product(db_conn, OTHER_BARCODE, "Other corn", corn.id)
	with pytest.raises(InventoryError, match="counts toward another item itself"):
		edit(db_conn, other, contains_product_id=linked_case.id)


def test_failed_edit_changes_nothing(db_conn, corn, can, linked_case):
	with pytest.raises(InventoryError):
		edit(db_conn, can, name="Renamed", category_name="Brand new", contains_product_id=can.id)
	assert inv.get_product(db_conn, can.id) == can
	assert inv.find_category_by_name(db_conn, "Brand new") is None


def test_failed_edit_after_creating_a_category_rolls_it_back(db_conn, can, monkeypatch):
	original = inv._move_to_category

	def broken_move(*args):
		original(*args)
		raise RuntimeError("disk full")

	monkeypatch.setattr(inv, "_move_to_category", broken_move)
	with pytest.raises(RuntimeError):
		edit(db_conn, can, category_name="Brand new")
	assert inv.find_category_by_name(db_conn, "Brand new") is None
	assert inv.get_product(db_conn, can.id) == can


# --- items without barcodes (guide 08)


def test_first_custom_code(db_conn):
	assert inv.next_custom_code(db_conn) == "FB00001"


def test_next_custom_code_follows_the_highest_in_use(db_conn, corn, can):
	inv.create_product(db_conn, "FB00001", "Apples", corn.id)
	inv.create_product(db_conn, "fb00009", "Bananas", corn.id)  # stored as FB00009
	inv.create_product(db_conn, "FBX12345", "Odd code", corn.id)  # not one of ours; ignored
	assert inv.next_custom_code(db_conn) == "FB00010"


def test_list_custom_products_by_category_then_name(db_conn, corn, can):
	produce = inv.create_category(db_conn, "Produce")
	bakery = inv.create_category(db_conn, "Bakery")
	old = inv.create_category(db_conn, "Old")
	inv.register_product(db_conn, inv.next_custom_code(db_conn), "bananas", "Produce")
	inv.register_product(db_conn, inv.next_custom_code(db_conn), "Apples", "Produce")
	inv.register_product(db_conn, inv.next_custom_code(db_conn), "Bread", "Bakery")
	inv.register_product(db_conn, inv.next_custom_code(db_conn), "Gone", "Old")
	inv.archive_category(db_conn, old.id)
	assert [p.name for p in inv.list_custom_products(db_conn)] == ["Bread", "Apples", "bananas"]  # not the can, not archived
	assert all(p.is_custom for p in inv.list_custom_products(db_conn))
