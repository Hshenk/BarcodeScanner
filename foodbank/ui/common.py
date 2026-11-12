"""Shared UI constants and helpers."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QComboBox, QCompleter

from foodbank.inventory import Reason

# Strong colors (text, borders, buttons) and light backgrounds.
GREEN = "#1e7e34"
RED = "#b02a37"
ORANGE = "#b35c00"
BLUE = "#1d4f91"
LIGHT_GREEN = "#e6f4ea"
LIGHT_RED = "#fdecea"

# How each reason is shown to volunteers.
REASON_LABELS = {
	Reason.DONATION: "Donation",
	Reason.DISTRIBUTED: "Given out",
	Reason.DISCARDED: "Thrown out",
	Reason.ADJUSTMENT: "Count correction",
	Reason.MISC: "Other",
}

def set_font(widget: QWidget, point_size: int, bold: bool = False) -> None:
	font = widget.font()
	font.setPointSize(point_size)
	font.setBold(bold)
	widget.setFont(font)

def no_focus(*widgets: QWidget) -> None:
	"""Stop widgets from taking keyboard focus (they still respond to clicks)."""
	for widget in widgets:
		widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)

def searchable_combo(choices: list[str], placeholder: str) -> QComboBox:
	"""An editable combo box that starts empty and suggests matching choices as you type."""
	box = QComboBox()
	box.setEditable(True)
	box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
	box.addItems(choices)
	box.setCurrentIndex(-1)
	box.lineEdit().setPlaceholderText(placeholder)
	completer = box.completer()
	completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
	completer.setFilterMode(Qt.MatchFlag.MatchContains)
	completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
	return box
