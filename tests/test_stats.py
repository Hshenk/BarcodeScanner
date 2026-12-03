from datetime import date, timedelta

import pytest

from foodbank import inventory as inv
from foodbank import stats
from foodbank.inventory import Reason
from foodbank.stats import Activity

TODAY = date(2026, 3, 31)


def at(conn, transaction, day, time="12:00:00"):
	"""Move an entry to another date, as if it had been recorded then."""
	conn.execute("UPDATE transactions SET timestamp = ? WHERE id = ?", (f"{day} {time}", transaction.id))
	return transaction


@pytest.fixture
def history(db_conn):
	"""Three months of history, ending on TODAY (2026-03-31).

	Canned corn: can (+ linked case of 24)
	  2026-01-10  +100 donation (can)
	  2026-02-20   -30 given out (can)
	  2026-02-25   -24 given out (case)
	  2026-03-05   +24 donation (case)
	  2026-03-10   -10 given out (can)
	  2026-03-12    -2 thrown out (can)
	  2026-03-15    -1 other out (can)
	  2026-03-20    -1 count correction (57 -> 56)
	  2026-03-25   -40 given out, UNDONE
	Beans: black beans
	  2026-02-15   +50 donation
	  2026-03-10    -5 given out
	  2026-03-15    +3 other in
	Produce (archived afterwards): apples
	  2026-03-02   +10 donation, -10 given out
	Pasta: no entries at all
	"""
	corn = inv.create_category(db_conn, "Canned corn")
	beans = inv.create_category(db_conn, "Beans")
	produce = inv.create_category(db_conn, "Produce")
	inv.create_category(db_conn, "Pasta")
	can = inv.create_product(db_conn, "036000291452", "Corn 15oz", corn.id)
	case = inv.create_product(db_conn, "10036000291459", "Corn case", corn.id, units_per_scan=24, contains_product_id=can.id)
	black = inv.create_product(db_conn, "4006381333931", "Black beans", beans.id)
	apples = inv.create_product(db_conn, "FB00001", "Apples (1 bag)", produce.id)

	at(db_conn, inv.add_stock(db_conn, can.id, count=100), "2026-01-10")
	at(db_conn, inv.add_stock(db_conn, black.id, count=50), "2026-02-15")
	at(db_conn, inv.remove_stock(db_conn, can.id, count=30), "2026-02-20")
	at(db_conn, inv.remove_stock(db_conn, case.id), "2026-02-25")
	at(db_conn, inv.add_stock(db_conn, apples.id, count=10), "2026-03-02", "09:00:00")
	at(db_conn, inv.remove_stock(db_conn, apples.id, count=10), "2026-03-02", "15:00:00")
	at(db_conn, inv.add_stock(db_conn, case.id), "2026-03-05")
	at(db_conn, inv.remove_stock(db_conn, can.id, count=10), "2026-03-10")
	at(db_conn, inv.remove_stock(db_conn, black.id, count=5), "2026-03-10")
	at(db_conn, inv.remove_stock(db_conn, can.id, count=2, reason=Reason.DISCARDED), "2026-03-12")
	at(db_conn, inv.remove_stock(db_conn, can.id, reason=Reason.MISC, note="Sent to church pantry"), "2026-03-15")
	at(db_conn, inv.add_stock(db_conn, black.id, count=3, reason=Reason.MISC, note="Bought"), "2026-03-15")
	at(db_conn, inv.adjust_to_count(db_conn, corn.id, 56), "2026-03-20")
	mistake = at(db_conn, inv.remove_stock(db_conn, can.id, count=40), "2026-03-25")
	inv.void_transaction(db_conn, mistake.id)
	inv.archive_category(db_conn, produce.id)
	return {"corn": corn, "beans": beans, "produce": produce, "can": can, "case": case, "black": black}


# --- usage rates and predictions


def test_no_history_no_rates(db_conn):
	assert stats.usage_rates(db_conn, TODAY) == {}


def test_usage_over_the_last_28_days(db_conn, history):
	rates = stats.usage_rates(db_conn, TODAY)
	# 2026-03-04 .. 03-31: corn 10 given + 2 thrown (not the "other" removal, the correction or the undone 40)
	assert rates == {
		history["corn"].id: pytest.approx(12 / 28),
		history["beans"].id: pytest.approx(5 / 28),
	}  # produce's apples were given out on 03-02, outside the window


def test_window_includes_the_oldest_day(db_conn, history):
	rates = stats.usage_rates(db_conn, date(2026, 3, 29))  # window 03-02 .. 03-29 now includes the apples
	assert rates[history["produce"].id] == pytest.approx(10 / 28)


def test_no_predictions_in_the_first_week(db_conn):
	corn = inv.create_category(db_conn, "Corn")
	can = inv.create_product(db_conn, "036000291452", "Corn", corn.id)
	at(db_conn, inv.add_stock(db_conn, can.id, count=50), (TODAY - timedelta(days=5)).isoformat())
	at(db_conn, inv.remove_stock(db_conn, can.id, count=20), TODAY.isoformat())
	assert stats.usage_rates(db_conn, TODAY) == {}  # 6 days of history


def test_short_history_averages_over_the_days_it_has(db_conn):
	corn = inv.create_category(db_conn, "Corn")
	can = inv.create_product(db_conn, "036000291452", "Corn", corn.id)
	at(db_conn, inv.add_stock(db_conn, can.id, count=50), (TODAY - timedelta(days=9)).isoformat())
	at(db_conn, inv.remove_stock(db_conn, can.id, count=20), TODAY.isoformat())
	assert stats.usage_rates(db_conn, TODAY) == {corn.id: pytest.approx(20 / 10)}  # 10 days of history


@pytest.mark.parametrize(
	"stock, rate, expected",
	[(40, 4.0, 10.0), (3, 4.0, 0.75), (0, 4.0, 0.0), (-5, 4.0, 0.0), (40, None, None), (40, 0.0, None)],
)
def test_days_left(stock, rate, expected):
	assert stats.days_left(stock, rate) == expected


def test_days_left_by_category(db_conn, history):
	levels = inv.list_stock_levels(db_conn)
	days = stats.days_left_by_category(db_conn, levels, TODAY)
	assert days[history["corn"].id] == pytest.approx(56 / (12 / 28))
	assert days[history["beans"].id] == pytest.approx(48 / (5 / 28))
	pasta = inv.find_category_by_name(db_conn, "Pasta")
	assert days[pasta.id] is None


@pytest.mark.parametrize("days, soon", [(None, False), (0.0, False), (0.5, True), (6.9, True), (7.0, False), (30, False)])
def test_runs_out_soon(days, soon):
	assert stats.runs_out_soon(days) is soon


@pytest.mark.parametrize(
	"days, text",
	[
		(None, "—"),
		(0.0, "Out"),
		(0.4, "Under a day"),
		(1.2, "About 1 day"),
		(9.4, "About 9 days"),
		(13.9, "About 14 days"),
		(14, "About 2 weeks"),
		(40, "About 6 weeks"),
		(59.9, "About 9 weeks"),
		(60, "Over 2 months"),
		(500, "Over 2 months"),
	],
)
def test_describe_days_left(days, text):
	assert stats.describe_days_left(days) == text


# --- period totals


def test_activity_arithmetic():
	a = Activity(donated=10, other_in=2, given_out=5, thrown_out=1, other_out=1, corrections=-2)
	assert a.received == 12
	assert a.net_change == 3
	assert a + Activity(donated=1, corrections=3) == Activity(11, 2, 5, 1, 1, 1)
	assert sum([a, a], Activity()) == a + a


def test_activity_by_category_for_march(db_conn, history):
	activity = stats.activity_by_category(db_conn, date(2026, 3, 1), date(2026, 4, 1))
	assert activity[history["corn"].id] == Activity(donated=24, given_out=10, thrown_out=2, other_out=1, corrections=-1)
	assert activity[history["beans"].id] == Activity(other_in=3, given_out=5)
	assert activity[history["produce"].id] == Activity(donated=10, given_out=10)


def test_activity_ranges_are_half_open(db_conn, history):
	february = stats.activity_by_category(db_conn, date(2026, 2, 1), date(2026, 3, 1))
	assert february[history["corn"].id] == Activity(given_out=54)  # 30 cans + one case of 24
	assert history["produce"].id not in february  # 03-02 belongs to March
	first_of_march = stats.activity_by_category(db_conn, date(2026, 3, 2), date(2026, 3, 3))
	assert first_of_march[history["produce"].id] == Activity(donated=10, given_out=10)  # the whole day, any time


def test_stock_at_the_end_of_a_period(db_conn, history):
	assert stats.stock_at(db_conn, date(2026, 3, 1)) == {history["corn"].id: 46, history["beans"].id: 50}
	end_of_march = stats.stock_at(db_conn, date(2026, 4, 1))
	assert end_of_march[history["corn"].id] == 56
	assert end_of_march[history["beans"].id] == 48
	assert end_of_march[history["produce"].id] == 0


def test_top_given_out_counts_cases_toward_their_item(db_conn, history):
	top = stats.top_given_out(db_conn, date(2026, 1, 1), date(2027, 1, 1))
	assert [(t.name, t.category, t.given_out) for t in top] == [
		("Corn 15oz", "Canned corn", 64),  # 30 + 24 (case) + 10; the undone 40 doesn't count
		("Apples (1 bag)", "Produce", 10),
		("Black beans", "Beans", 5),
	]
	assert len(stats.top_given_out(db_conn, date(2026, 1, 1), date(2027, 1, 1), limit=2)) == 2


def test_month_report(db_conn, history):
	report = stats.month_report(db_conn, 2026, 3, today=date(2026, 4, 2))
	assert report.heading == "Monthly report: March 2026"
	assert report.subheading == "2026-03-01 to 2026-03-31  ·  printed 2026-04-02"
	assert report.months is None
	assert report.totals == Activity(donated=34, other_in=3, given_out=25, thrown_out=2, other_out=1, corrections=-1)
	assert report.totals.net_change == 8
	assert [(c.name, c.stock_at_end) for c in report.categories] == [
		("Beans", 48),
		("Canned corn", 56),
		("Produce", 0),  # archived, but it had activity in March
	]  # Pasta never had anything, so it's left out
	# Corn and apples are tied at 10; ties are broken by item, so the order never changes between printouts.
	assert [(t.name, t.given_out) for t in report.top_items] == [("Corn 15oz", 10), ("Apples (1 bag)", 10), ("Black beans", 5)]


def test_current_month_is_marked_so_far(db_conn, history):
	assert stats.month_report(db_conn, 2026, 3, today=TODAY).heading == "Monthly report: March 2026 (so far)"


def test_december_report_ends_at_new_year(db_conn):
	report = stats.month_report(db_conn, 2025, 12, today=TODAY)
	assert report.subheading.startswith("2025-12-01 to 2025-12-31")


def test_categories_with_stock_but_no_activity_are_included(db_conn, history):
	april = stats.month_report(db_conn, 2026, 4, today=date(2026, 5, 1))
	assert [(c.name, c.activity, c.stock_at_end) for c in april.categories] == [
		("Beans", Activity(), 48),
		("Canned corn", Activity(), 56),
	]
	assert april.top_items == []


def test_year_report_so_far(db_conn, history):
	report = stats.year_report(db_conn, 2026, today=TODAY)
	assert report.heading == "Yearly report: 2026 (so far)"
	assert [m.label for m in report.months] == ["January", "February", "March"]
	assert [m.activity.received for m in report.months] == [100, 50, 37]
	assert [m.activity.given_out for m in report.months] == [0, 54, 25]
	assert report.totals.received == 187
	assert sum(m.activity.net_change for m in report.months) == report.totals.net_change


def test_past_year_has_all_twelve_months(db_conn, history):
	report = stats.year_report(db_conn, 2025, today=TODAY)
	assert report.heading == "Yearly report: 2025"
	assert len(report.months) == 12
	assert report.totals == Activity()
	assert report.categories == []
