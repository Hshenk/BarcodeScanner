"""Barcode cleanup and validation.

Scanners send barcodes as typed text. normalize() turns that text into one
consistent form, so the same product always produces the same string no matter
how the scanner is configured.
"""

import re

CUSTOM_PREFIX = "FB"

MIN_LENGTH = 6
MAX_LENGTH = 32
_ALLOWED_CHARACTERS = re.compile(r"[A-Z0-9]+")

class InvalidBarcodeError(ValueError):
	"""The text can't be a barcode we understand. The message is written for the user."""


def gtin_check_digit(digits: str) -> int:
	"""The GS1 check digit for the given digits (everything except the check digit itself)."""
	total = 0
	for position, digit in enumerate(reversed(digits)):
		weight = 3 if position % 2 == 0 else 1
		total += int(digit) * weight
	return (10 - total % 10) % 10

def has_valid_check_digit(code: str) -> bool:
	"""True if the last digit of a UPC-A / EAN-13 / GTIN-14 code is correct."""
	return gtin_check_digit(code[:-1]) == int(code[-1])

def normalize(raw: str) -> str:
	"""Clean up scanned or typed text into the form we store.

	Raises InvalidBarcodeError if the text can't be a barcode.
	"""
	code = raw.strip().upper()
	if not code:
		raise InvalidBarcodeError("No barcode was entered.")
	if len(code) < MIN_LENGTH:
		raise InvalidBarcodeError(f'"{code}" is too short to be a barcode.')
	if len(code) > MAX_LENGTH:
		raise InvalidBarcodeError("That's too long to be a barcode.")
	if not _ALLOWED_CHARACTERS.fullmatch(code):
		raise InvalidBarcodeError(
			f'"{code}" contains characters a barcode shouldn\'t have. If this '
			"happened while scanning, the scanner's keyboard language setting "
			"may need to be changed to match the computer."
		)

	if code.isdigit() and len(code) in (12, 13, 14):
		if not has_valid_check_digit(code):
			raise InvalidBarcodeError(
				f"{code} isn't a valid product barcode (the last digit doesn't match). "
				"If you typed it, please check for a typo."
			)
		if len(code) == 12:
			# UPC-A -> EAN-13. Same number, so both scanner settings give the same result.
			code = "0" + code
		elif len(code) == 14 and code.startswith("0"):
			code = code[1:]

	return code

def is_custom_code(code: str) -> bool:
	return code.startswith(CUSTOM_PREFIX)

def custom_code(number: int) -> str:
	"""Our own code for an item without a barcode: 42 -> "FB00042"."""
	return f"{CUSTOM_PREFIX}{number:05d}"


def custom_code_number(code: str) -> int | None:
	"""The number in one of our codes ("FB00042" -> 42), or None if it isn't one."""
	if not is_custom_code(code):
		return None
	digits = code[len(CUSTOM_PREFIX):]
	return int(digits) if digits.isdigit() else None
