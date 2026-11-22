import pytest

from foodbank import barcodes
from foodbank.barcodes import InvalidBarcodeError, normalize

UPC_A = "036000291452"          # 12-digit UPC-A, valid check digit
UPC_A_AS_EAN13 = "0036000291452"
EAN_13 = "4006381333931"        # 13-digit EAN-13 from outside the US
CASE_GTIN_14 = "10036000291459" # 14-digit case code (indicator digit 1)


# --- check digits


@pytest.mark.parametrize(
	"code",
	[UPC_A, UPC_A_AS_EAN13, EAN_13, CASE_GTIN_14, "00036000291452"],
)
def test_valid_check_digits(code):
	assert barcodes.has_valid_check_digit(code)


@pytest.mark.parametrize("code", ["036000291453", "4006381333930", "10036000291458"])
def test_invalid_check_digits(code):
	assert not barcodes.has_valid_check_digit(code)


def test_check_digit_worked_example_from_guide():
	assert barcodes.gtin_check_digit("03600029145") == 2


def test_leading_zeros_do_not_change_check_digit():
	assert barcodes.gtin_check_digit("03600029145") == barcodes.gtin_check_digit("003600029145")


# --- normalization of product barcodes


def test_upc_a_is_stored_as_ean_13():
	assert normalize(UPC_A) == UPC_A_AS_EAN13


def test_upc_a_and_its_ean_13_form_normalize_the_same():
	assert normalize(UPC_A) == normalize(UPC_A_AS_EAN13)


def test_ean_13_is_unchanged():
	assert normalize(EAN_13) == EAN_13


def test_gtin_14_with_leading_zero_is_shortened_to_ean_13():
	assert normalize("0" + UPC_A_AS_EAN13) == UPC_A_AS_EAN13


def test_case_gtin_14_is_kept_as_is():
	assert normalize(CASE_GTIN_14) == CASE_GTIN_14


def test_eight_digit_codes_are_accepted_without_check_digit_validation():
	# Could be UPC-E or EAN-8; we can't tell, so we don't validate.
	assert normalize("04963406") == "04963406"
	assert normalize("04963407") == "04963407"


@pytest.mark.parametrize("raw", [UPC_A + "\r\n", "  " + UPC_A, UPC_A + "\t", f"\n{UPC_A}\n"])
def test_whitespace_from_scanner_is_stripped(raw):
	assert normalize(raw) == UPC_A_AS_EAN13


def test_bad_check_digit_is_rejected_with_typo_hint():
	with pytest.raises(InvalidBarcodeError, match="typo"):
		normalize("036000291453")


# --- custom codes


def test_custom_codes_are_uppercased():
	assert normalize("fb00042") == "FB00042"


def test_is_custom_code():
	assert barcodes.is_custom_code("FB00042")
	assert not barcodes.is_custom_code(UPC_A_AS_EAN13)


# --- garbage input


@pytest.mark.parametrize("raw", ["", "   ", "\r\n"])
def test_empty_input_is_rejected(raw):
	with pytest.raises(InvalidBarcodeError, match="No barcode"):
		normalize(raw)


def test_too_short_is_rejected():
	with pytest.raises(InvalidBarcodeError, match="too short"):
		normalize("12")


def test_too_long_is_rejected():
	with pytest.raises(InvalidBarcodeError, match="too long"):
		normalize("1" * 33)


@pytest.mark.parametrize(
	"raw",
	[
		"à&é\"'(-è_çà",                # digits typed with the wrong keyboard layout
		"https://example.com/promo",   # a QR code
		"FB 00042",                    # space in the middle
		"０３６０００２９１４５２",     # full-width digits
	],
)
def test_unexpected_characters_are_rejected_with_keyboard_hint(raw):
	with pytest.raises(InvalidBarcodeError, match="keyboard language"):
		normalize(raw)


def test_invalid_barcode_error_is_a_value_error():
	assert issubclass(InvalidBarcodeError, ValueError)


# --- our FB codes (guide 08)


@pytest.mark.parametrize("number, code", [(1, "FB00001"), (42, "FB00042"), (99999, "FB99999"), (123456, "FB123456")])
def test_custom_code_format(number, code):
	assert barcodes.custom_code(number) == code
	assert barcodes.custom_code_number(code) == number


@pytest.mark.parametrize("code", ["0036000291452", "FBX00042", "FB", "FB12A45"])
def test_custom_code_number_ignores_other_codes(code):
	assert barcodes.custom_code_number(code) is None


def test_custom_codes_pass_normalization_unchanged():
	assert normalize(barcodes.custom_code(7)) == "FB00007"
