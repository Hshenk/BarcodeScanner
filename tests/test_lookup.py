import http.client
import io
import json
import urllib.error
import urllib.request

import pytest

from foodbank import lookup
from foodbank.inventory import MAX_NAME_LENGTH
from foodbank.lookup import lookup_product_name, name_from_response

# Real responses from the Open Food Facts API (fields=product_name,brands,quantity).
PROGRESSO = {
	"code": "0041196910759",
	"product": {"brands": "Progresso", "product_name": "Beef & Vegetable Soup", "quantity": "18.5 oz."},
	"status": 1,
	"status_verbose": "product found",
}
NUTELLA = {
	"code": "3017620422003",
	"product": {"brands": "Nutella, Ferrero", "product_name": "Nutella", "quantity": "400 g e"},
	"status": 1,
	"status_verbose": "product found",
}
NOT_FOUND = {"code": "2999999999994", "status": 0, "status_verbose": "product not found"}


def response_with(product):
	return {"status": 1, "product": product}


# --- building names from responses


def test_brand_name_and_quantity_are_combined():
	assert name_from_response(PROGRESSO) == "Progresso Beef & Vegetable Soup 18.5 oz."


def test_brand_already_in_name_is_not_repeated_and_first_brand_is_used():
	assert name_from_response(NUTELLA) == "Nutella 400 g e"


def test_first_of_several_brands_is_used():
	data = response_with({"brands": "Great Value, Walmart", "product_name": "Sweet Corn"})
	assert name_from_response(data) == "Great Value Sweet Corn"


def test_quantity_already_in_name_is_not_repeated():
	data = response_with({"brands": "Hormel", "product_name": "Chili 15 oz", "quantity": "15 oz"})
	assert name_from_response(data) == "Hormel Chili 15 oz"


def test_name_without_brand_or_quantity():
	assert name_from_response(response_with({"product_name": "Rolled oats"})) == "Rolled oats"


def test_whitespace_is_cleaned_up():
	data = response_with({"brands": "  Bush's ", "product_name": "Black\n Beans  ", "quantity": " 15  oz "})
	assert name_from_response(data) == "Bush's Black Beans 15 oz"


def test_long_names_are_cut_to_the_maximum_length():
	data = response_with({"product_name": "Soup " * 40})
	name = name_from_response(data)
	assert len(name) <= MAX_NAME_LENGTH
	assert name == name.strip()


@pytest.mark.parametrize(
	"data",
	[
		NOT_FOUND,
		None,
		"not a dict",
		[],
		{"status": 1},
		{"status": 1, "product": "oops"},
		response_with({}),
		response_with({"product_name": ""}),
		response_with({"product_name": "   "}),
		response_with({"product_name": None, "brands": "Progresso"}),
		response_with({"product_name": 12345}),
	],
)
def test_unusable_responses_give_none(data):
	assert name_from_response(data) is None


def test_non_string_brand_and_quantity_are_ignored():
	data = response_with({"product_name": "Rice", "brands": ["Uncle Ben's"], "quantity": 2})
	assert name_from_response(data) == "Rice"


# --- the network request (urlopen is replaced, so no real network is used)


class FakeUrlopen:
	"""Stands in for urllib.request.urlopen: records the request, then returns or raises."""

	def __init__(self, result):
		self.result = result
		self.requests = []

	def __call__(self, request, timeout=None):
		self.requests.append((request, timeout))
		if isinstance(self.result, BaseException):
			raise self.result
		return io.BytesIO(self.result)


@pytest.fixture
def fake_urlopen(monkeypatch):
	def install(result):
		fake = FakeUrlopen(result)
		monkeypatch.setattr(urllib.request, "urlopen", fake)
		return fake

	return install


def test_successful_lookup(fake_urlopen):
	fake = fake_urlopen(json.dumps(PROGRESSO).encode())
	assert lookup_product_name("041196910759") == "Progresso Beef & Vegetable Soup 18.5 oz."

	request, timeout = fake.requests[0]
	assert "/product/041196910759.json" in request.full_url
	assert request.full_url.startswith("https://world.openfoodfacts.org/")
	assert request.get_header("User-agent") == lookup.USER_AGENT
	assert timeout == lookup.TIMEOUT_SECONDS


def test_product_not_in_database(fake_urlopen):
	fake_urlopen(json.dumps(NOT_FOUND).encode())
	assert lookup_product_name("2999999999994") is None


@pytest.mark.parametrize(
	"error",
	[
		urllib.error.URLError("no internet"),
		TimeoutError("timed out"),
		urllib.error.HTTPError("https://example", 404, "Not Found", {}, None),
		urllib.error.HTTPError("https://example", 503, "Service Unavailable", {}, None),
		ConnectionResetError("connection reset"),
		http.client.IncompleteRead(b"partial"),
	],
)
def test_network_failures_give_none(fake_urlopen, error):
	fake_urlopen(error)
	assert lookup_product_name("041196910759") is None


def test_invalid_json_gives_none(fake_urlopen):
	fake_urlopen(b"<html>Service temporarily unavailable</html>")
	assert lookup_product_name("041196910759") is None


@pytest.mark.parametrize("barcode", ["FB00042", "ABC123456"])
def test_non_numeric_barcodes_are_not_looked_up(fake_urlopen, barcode):
	fake = fake_urlopen(json.dumps(PROGRESSO).encode())
	assert lookup_product_name(barcode) is None
	assert fake.requests == []
