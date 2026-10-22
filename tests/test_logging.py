import logging
import sys

import pytest

from foodbank.logging_setup import setup_logging


@pytest.fixture
def restore_logging():
    """Undo setup_logging()'s global changes after the test."""
    root = logging.getLogger()
    old_handlers = root.handlers[:]
    old_level = root.level
    old_hook = sys.excepthook
    yield
    for handler in root.handlers[:]:
        if handler not in old_handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(old_level)
    sys.excepthook = old_hook


def _flush_all():
    for handler in logging.getLogger().handlers:
        handler.flush()


def test_messages_are_written_to_log_file(data_dir, restore_logging):
    log_file = setup_logging()
    logging.getLogger("test").info("hello from the test")
    _flush_all()

    assert log_file == data_dir / "logs" / "foodbank.log"
    assert "hello from the test" in log_file.read_text(encoding="utf-8")


def test_uncaught_exceptions_are_logged(data_dir, restore_logging):
    log_file = setup_logging()
    try:
        raise ValueError("something broke")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    _flush_all()

    contents = log_file.read_text(encoding="utf-8")
    assert "Uncaught exception" in contents
    assert "ValueError: something broke" in contents
