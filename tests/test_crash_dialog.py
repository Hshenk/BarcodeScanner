import logging
import sys

import pytest

from foodbank.logging_setup import setup_logging
from foodbank.ui import crash_dialog


@pytest.fixture
def restore_hooks():
	"""Put sys.excepthook and the root logger back the way they were."""
	root = logging.getLogger()
	old_handlers, old_level, old_hook = root.handlers[:], root.level, sys.excepthook
	yield
	for handler in root.handlers[:]:
		if handler not in old_handlers:
			root.removeHandler(handler)
			handler.close()
	root.setLevel(old_level)
	sys.excepthook = old_hook


@pytest.fixture
def shown(monkeypatch):
	"""Record dialogs instead of showing them."""
	details = []
	monkeypatch.setattr(crash_dialog, "_ask", details.append)
	return details


def raise_and_report(exception):
	try:
		raise exception
	except BaseException:
		sys.excepthook(*sys.exc_info())


def test_uncaught_exception_is_logged_and_shown(qapp, data_dir, restore_hooks, shown):
	log_file = setup_logging()
	crash_dialog.install_crash_dialog()

	raise_and_report(RuntimeError("test crash"))

	for handler in logging.getLogger().handlers:
		handler.flush()
	assert "RuntimeError: test crash" in log_file.read_text(encoding="utf-8")  # guide 01's hook still runs
	assert len(shown) == 1
	assert "Traceback" in shown[0] and "RuntimeError: test crash" in shown[0]


def test_keyboard_interrupt_shows_no_dialog(qapp, restore_hooks, shown, monkeypatch):
	monkeypatch.setattr(sys, "excepthook", lambda *args: None)
	crash_dialog.install_crash_dialog()
	raise_and_report(KeyboardInterrupt())
	assert shown == []


def test_previous_hook_runs_first(qapp, restore_hooks, shown, monkeypatch):
	calls = []
	monkeypatch.setattr(sys, "excepthook", lambda *args: calls.append("previous"))
	monkeypatch.setattr(crash_dialog, "_ask", lambda details: calls.append("dialog"))
	crash_dialog.install_crash_dialog()
	raise_and_report(ValueError("x"))
	assert calls == ["previous", "dialog"]


def test_only_one_dialog_at_a_time(qapp, monkeypatch):
	calls = []

	def ask_and_fail_again(details):
		calls.append(details)
		crash_dialog.show_crash_dialog("second error while the dialog is open")

	monkeypatch.setattr(crash_dialog, "_ask", ask_and_fail_again)
	crash_dialog.show_crash_dialog("first error")
	assert calls == ["first error"]
	assert crash_dialog._showing is False  # reset afterwards


def test_flag_is_reset_even_if_the_dialog_fails(qapp, monkeypatch):
	def broken(details):
		raise RuntimeError("dialog broke")

	monkeypatch.setattr(crash_dialog, "_ask", broken)
	with pytest.raises(RuntimeError):
		crash_dialog.show_crash_dialog("error")
	assert crash_dialog._showing is False


def test_no_dialog_without_an_application(monkeypatch, shown):
	monkeypatch.setattr(crash_dialog.QApplication, "instance", staticmethod(lambda: None))
	crash_dialog.show_crash_dialog("early error")
	assert shown == []
