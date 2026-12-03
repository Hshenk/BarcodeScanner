"""Usage rates, predictions, and totals for a period. No Qt here: plain numbers from the history."""

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from foodbank import inventory as inv
from foodbank.inventory import StockLevel

USAGE_WINDOW_DAYS = 28  # average usage over the last 4 weeks
MIN_HISTORY_DAYS = 7  # no predictions until the program has a week of history
SOON_DAYS = 7  # "runs out within a week"


# --- Predictions ---------------------------------------------------------------------


def usage_rates(conn: sqlite3.Connection, today: date) -> dict[int, float]:
	"""Average daily usage (given out + thrown out) per category, over the last 28 days.

	Empty until there's at least a week of history. Categories with no recent use are left out.
	"""
	first = conn.execute("SELECT MIN(timestamp) FROM transactions WHERE voided = 0").fetchone()[0]
	if first is None:
		return {}
	history_days = (today - date.fromisoformat(first[:10])).days + 1
	if history_days < MIN_HISTORY_DAYS:
		return {}
	days = min(USAGE_WINDOW_DAYS, history_days)
	since = (today - timedelta(days=days - 1)).isoformat()
	rows = conn.execute(
		"""
		SELECT category_id, -SUM(quantity) AS used
		FROM transactions
		WHERE voided = 0 AND reason IN ('distributed', 'discarded') AND timestamp >= ?
		GROUP BY category_id
		""",
		(since,),
	)
	return {row["category_id"]: row["used"] / days for row in rows if row["used"] > 0}


def days_left(stock: int, rate: float | None) -> float | None:
	"""How many days the stock lasts at this rate. None if there's no recent usage to go on."""
	if not rate:
		return None
	return 0.0 if stock <= 0 else stock / rate


def days_left_by_category(conn: sqlite3.Connection, levels: list[StockLevel], today: date) -> dict[int, float | None]:
	rates = usage_rates(conn, today)
	return {level.category_id: days_left(level.quantity, rates.get(level.category_id)) for level in levels}


def runs_out_soon(days: float | None) -> bool:
	return days is not None and 0 < days < SOON_DAYS


def describe_days_left(days: float | None) -> str:
	if days is None:
		return "—"
	if days <= 0:
		return "Out"
	if days < 1:
		return "Under a day"
	if days < 14:
		whole = round(days)
		return "About 1 day" if whole == 1 else f"About {whole} days"
	if days < 60:
		return f"About {round(days / 7)} weeks"
	return "Over 2 months"


# --- Totals for a period ------------------------------------------------------------------


@dataclass(frozen=True)
class Activity:
	"""What happened during a period. Every number is a positive count except `corrections`."""

	donated: int = 0
	other_in: int = 0
	given_out: int = 0
	thrown_out: int = 0
	other_out: int = 0
	corrections: int = 0  # net: positive if counts were corrected upward

	@property
	def received(self) -> int:
		return self.donated + self.other_in

	@property
	def net_change(self) -> int:
		return self.received - self.given_out - self.thrown_out - self.other_out + self.corrections

	def __add__(self, other: "Activity") -> "Activity":
		return Activity(
			self.donated + other.donated,
			self.other_in + other.other_in,
			self.given_out + other.given_out,
			self.thrown_out + other.thrown_out,
			self.other_out + other.other_out,
			self.corrections + other.corrections,
		)


@dataclass(frozen=True)
class CategoryActivity:
	name: str
	activity: Activity
	stock_at_end: int


@dataclass(frozen=True)
class MonthActivity:
	label: str  # "January"
	activity: Activity


@dataclass(frozen=True)
class TopItem:
	name: str
	category: str
	given_out: int


@dataclass(frozen=True)
class PeriodReport:
	heading: str  # "Monthly report: November 2026"
	subheading: str  # "2026-11-01 to 2026-11-30  ·  printed 2026-12-03"
	totals: Activity
	categories: list[CategoryActivity]
	months: list[MonthActivity] | None  # only for yearly reports
	top_items: list[TopItem]


_ACTIVITY_COLUMNS = """
	SUM(CASE WHEN reason = 'donation' THEN quantity ELSE 0 END) AS donated,
	SUM(CASE WHEN reason = 'misc' AND quantity > 0 THEN quantity ELSE 0 END) AS other_in,
	SUM(CASE WHEN reason = 'distributed' THEN -quantity ELSE 0 END) AS given_out,
	SUM(CASE WHEN reason = 'discarded' THEN -quantity ELSE 0 END) AS thrown_out,
	SUM(CASE WHEN reason = 'misc' AND quantity < 0 THEN -quantity ELSE 0 END) AS other_out,
	SUM(CASE WHEN reason = 'adjustment' THEN quantity ELSE 0 END) AS corrections
"""


def _activity(row: sqlite3.Row) -> Activity:
	return Activity(
		row["donated"], row["other_in"], row["given_out"], row["thrown_out"], row["other_out"], row["corrections"]
	)


def activity_by_category(conn: sqlite3.Connection, start: date, end: date) -> dict[int, Activity]:
	"""Activity per category from `start` up to (not including) `end`."""
	rows = conn.execute(
		f"""
		SELECT category_id, {_ACTIVITY_COLUMNS}
		FROM transactions
		WHERE voided = 0 AND timestamp >= ? AND timestamp < ?
		GROUP BY category_id
		""",
		(start.isoformat(), end.isoformat()),
	)
	return {row["category_id"]: _activity(row) for row in rows}


def stock_at(conn: sqlite3.Connection, end: date) -> dict[int, int]:
	"""Each category's stock at the start of `end` (that is, after everything before that day)."""
	rows = conn.execute(
		"SELECT category_id, SUM(quantity) AS stock FROM transactions "
		"WHERE voided = 0 AND timestamp < ? GROUP BY category_id",
		(end.isoformat(),),
	)
	return {row["category_id"]: row["stock"] for row in rows}


def top_given_out(conn: sqlite3.Connection, start: date, end: date, limit: int = 10) -> list[TopItem]:
	"""The items given out most during the period (cases count toward the item inside them)."""
	rows = conn.execute(
		"""
		SELECT COALESCE(p.contains_product_id, p.id) AS item_id, -SUM(t.quantity) AS given_out
		FROM transactions t
		JOIN products p ON p.id = t.product_id
		WHERE t.voided = 0 AND t.reason = 'distributed' AND t.timestamp >= ? AND t.timestamp < ?
		GROUP BY item_id
		ORDER BY given_out DESC, item_id
		LIMIT ?
		""",
		(start.isoformat(), end.isoformat(), limit),
	)
	top = []
	for row in rows:
		item = inv.get_product(conn, row["item_id"])
		top.append(TopItem(item.name, inv.get_category(conn, item.category_id).name, row["given_out"]))
	return top


def _period_report(
	conn: sqlite3.Connection, start: date, end: date, heading: str, today: date, months: list[MonthActivity] | None
) -> PeriodReport:
	last_day = end - timedelta(days=1)
	if start <= today <= last_day:
		heading += " (so far)"
	activity = activity_by_category(conn, start, end)
	stock = stock_at(conn, end)
	categories = [
		CategoryActivity(category.name, activity.get(category.id, Activity()), stock.get(category.id, 0))
		for category in inv.list_categories(conn, include_archived=True)
		if category.id in activity or stock.get(category.id, 0) != 0
	]
	totals = sum(activity.values(), Activity())
	return PeriodReport(
		heading=heading,
		subheading=f"{start.isoformat()} to {last_day.isoformat()}  ·  printed {today.isoformat()}",
		totals=totals,
		categories=categories,
		months=months,
		top_items=top_given_out(conn, start, end),
	)


def month_report(conn: sqlite3.Connection, year: int, month: int, today: date) -> PeriodReport:
	start = date(year, month, 1)
	end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
	heading = f"Monthly report: {calendar.month_name[month]} {year}"
	return _period_report(conn, start, end, heading, today, months=None)


def year_report(conn: sqlite3.Connection, year: int, today: date) -> PeriodReport:
	last_month = today.month if year == today.year else 12
	months = []
	for month in range(1, last_month + 1):
		month_start = date(year, month, 1)
		month_end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
		total = sum(activity_by_category(conn, month_start, month_end).values(), Activity())
		months.append(MonthActivity(calendar.month_name[month], total))
	return _period_report(conn, date(year, 1, 1), date(year + 1, 1, 1), f"Yearly report: {year}", today, months)
