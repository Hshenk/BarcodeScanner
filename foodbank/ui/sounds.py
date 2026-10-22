"""Short feedback sounds, using the standard Windows system sounds."""

from PySide6.QtWidgets import QApplication

try:
	import winsound
except ImportError:
	winsound = None

def play(kind: str) -> None:
	"""Play the sound for a feedback kind: "success", "warning" or "error". Anything else is silent."""
	if kind not in ("success", "warning", "error"):
		return
	if winsound is None:
		QApplication.beep()
		return
	sound = {
		"success": winsound.MB_OK,
		"warning": winsound.MB_ICONEXCLAMATION,
		"error": winsound.MB_ICONHAND,
	}[kind]
	winsound.MessageBeep(sound)