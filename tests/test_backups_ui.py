from datetime import date, datetime, timedelta

import pytest

from foodbank import backup, db
from foodbank import inventory as inv
from foodbank.ui import backups as backups_ui
from foodbank.ui.backups import EXTRA_FOLDER_KEY, BackupDialog, BackupKeeper


@pytest.fixture
def stock(db_conn):
	corn = inv.create_category(db_conn, "Canned corn")
	can = inv.create_product(db_conn, "036000291452", "Corn 15oz", corn.id)
	inv.add_stock(db_conn, can.id, count=12)


@pytest.fixture
def folder(tmp_path):
	return tmp_path / "backups"


@pytest.fixture
def make_keeper(qapp, db_conn, folder):
	keepers = []

	def make():
		keeper = BackupKeeper(db_conn, folder=folder)
		keepers.append(keeper)
		return keeper

	yield make
	for keeper in keepers:
		keeper._timer.stop()
		keeper.deleteLater()


def old_backup(folder, days_ago, time="091500"):
	folder.mkdir(parents=True, exist_ok=True)
	day = date.today() - timedelta(days=days_ago)
	path = folder / f"inventory-{day.isoformat()}-{time}.db"
	path.write_bytes(b"")
	return path


# --- making backups


def test_backup_if_needed_makes_one_per_day(make_keeper, folder, stock):
	keeper = make_keeper()
	assert keeper.backup_if_needed() is True
	assert keeper.backup_if_needed() is False
	assert len(backup.list_backups(folder)) == 1
	assert backup.backup_time(backup.latest_backup(folder)).date() == date.today()


def test_backup_if_needed_after_an_old_backup(make_keeper, folder, stock):
	old_backup(folder, days_ago=1)
	assert make_keeper().backup_if_needed() is True
	assert len(backup.list_backups(folder)) == 2


def test_backup_now_always_makes_one(make_keeper, folder, stock, monkeypatch):
	keeper = make_keeper()
	keeper.backup_now()
	times = iter([datetime(2026, 11, 24, 10, 0, 0)])
	monkeypatch.setattr(backup, "datetime", type("FixedDatetime", (datetime,), {"now": staticmethod(lambda: next(times))}))
	keeper.backup_now()
	assert len(backup.list_backups(folder)) == 2


def test_status_signal_after_a_backup(make_keeper, stock):
	keeper = make_keeper()
	seen = []
	keeper.status_changed.connect(seen.append)
	keeper.backup_now()
	assert len(seen) == 1 and seen[0].startswith("Backed up today at ")


def test_the_timer_checks_every_hour(make_keeper):
	keeper = make_keeper()
	assert keeper._timer.isActive()
	assert keeper._timer.interval() == 60 * 60 * 1000
	assert not keeper._timer.isSingleShot()


# --- status text


def test_status_with_no_backups(make_keeper):
	assert make_keeper().status == "No backups yet"


@pytest.mark.parametrize(
	"days_ago, expected",
	[
		(0, "Backed up today at 09:15"),
		(1, "Last backup: yesterday at 09:15"),
		(4, f"Last backup: {(date.today() - timedelta(days=4)).isoformat()} (4 days ago)"),
	],
)
def test_status_describes_the_newest_backup(make_keeper, folder, days_ago, expected):
	old_backup(folder, days_ago)
	assert make_keeper().status == expected


def test_failed_backup_is_reported_until_one_works(make_keeper, folder, stock, monkeypatch):
	keeper = make_keeper()

	def broken(*args, **kwargs):
		raise backup.BackupError("disk trouble")

	monkeypatch.setattr(backup, "make_daily_backup", broken)
	assert keeper.backup_now() is False
	assert keeper.status == "Backup problem: the backup failed (disk trouble)"
	monkeypatch.undo()
	assert keeper.backup_now() is True
	assert keeper.status.startswith("Backed up today")


# --- the extra folder


def test_extra_folder_setting(make_keeper, db_conn, tmp_path):
	keeper = make_keeper()
	assert keeper.extra_folder() is None
	seen = []
	keeper.status_changed.connect(seen.append)
	keeper.set_extra_folder(tmp_path / "USB")
	assert keeper.extra_folder() == tmp_path / "USB"
	assert db.get_setting(db_conn, EXTRA_FOLDER_KEY) == str(tmp_path / "USB")
	keeper.set_extra_folder(None)
	assert keeper.extra_folder() is None
	assert len(seen) == 2


def test_extra_copy_is_made(make_keeper, tmp_path, stock):
	extra = tmp_path / "USB"
	extra.mkdir()
	keeper = make_keeper()
	keeper.set_extra_folder(extra)
	keeper.backup_now()
	assert len(backup.list_backups(extra)) == 1


def test_extra_copy_failure_is_a_problem_but_the_backup_counts(make_keeper, folder, tmp_path, stock):
	keeper = make_keeper()
	keeper.set_extra_folder(tmp_path / "unplugged")
	assert keeper.backup_now() is True
	assert keeper.status.startswith("Backup problem: the extra copy failed")
	assert len(backup.list_backups(folder)) == 1


# --- the dialog


@pytest.fixture
def dialog(make_keeper):
	widget = BackupDialog(make_keeper())
	yield widget
	widget.deleteLater()


def test_dialog_shows_the_folder_and_status(dialog, folder):
	texts = [label.text() for label in dialog.findChildren(type(dialog.status_label))]
	assert any(str(folder) in text for text in texts)
	assert dialog.count_label.text() == "No backups yet."
	assert dialog.status_label.text() == "No backups yet"
	assert "none" in dialog.extra_label.text()
	assert not dialog.no_extra_button.isEnabled()
	assert not dialog.close_button.autoDefault()


def test_dialog_back_up_now(dialog, folder, stock):
	dialog.backup_button.click()
	assert dialog.count_label.text().startswith("1 backups here. Newest: ")
	assert dialog.status_label.text().startswith("Backed up today")


def test_dialog_choose_extra_folder_copies_right_away(dialog, tmp_path, stock, monkeypatch):
	extra = tmp_path / "USB"
	extra.mkdir()
	monkeypatch.setattr(dialog, "_ask_folder", lambda: extra)
	dialog.extra_button.click()
	assert str(extra) in dialog.extra_label.text()
	assert len(backup.list_backups(extra)) == 1
	assert dialog.no_extra_button.isEnabled()
	dialog.no_extra_button.click()
	assert "none" in dialog.extra_label.text()


def test_dialog_cancelled_folder_choice(dialog, monkeypatch):
	monkeypatch.setattr(dialog, "_ask_folder", lambda: None)
	dialog.choose_extra_folder()
	assert dialog.keeper.extra_folder() is None


def test_dialog_shows_problems_in_red(dialog, tmp_path, stock, monkeypatch):
	monkeypatch.setattr(dialog, "_ask_folder", lambda: tmp_path / "unplugged")
	dialog.choose_extra_folder()
	assert dialog.status_label.text().startswith("Backup problem")
	assert backups_ui.RED in dialog.status_label.styleSheet()


def test_open_folder_asks_windows_to_show_it(dialog, folder, monkeypatch):
	opened = []
	monkeypatch.setattr(backups_ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
	dialog.open_button.click()
	assert opened == [folder.as_posix()]
