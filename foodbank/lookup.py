"""Optional product-name lookup using Open Food Facts (https://world.openfoodfacts.org).

The program must work the same with or without internet, so every failure
(offline, slow connection, unknown product, unexpected response) just returns
None. Only the barcode number is sent.
"""

import http.client
import json
import logging
import urllib.request

from foodbank import __version__
from foodbank.inventory import MAX_NAME_LENGTH

log = logging.getLogger(__name__)

API_URL = "https://world.openfoodfacts.org/api/v2/product/{barcode}.json?fields=product_name,brands,quantity"
# Open Food Facts asks apps to identify themselves.
USER_AGENT = f"FoodBankInventory/{__version__}"
TIMEOUT_SECONDS = 5

def lookup_product_name(barcode: str, timeout: float = TIMEOUT_SECONDS) -> str | None:
	"""Ask Open Food Facts for a product name. Returns None if there's no usable answer."""
	if not barcode.isdigit():
		return None # Skip our custom barcodes
	request = urllib.request.Request(API_URL.format(barcode=barcode), headers={"User-Agent": USER_AGENT})
	try:
		with urllib.request.urlopen(request, timeout=timeout) as response:
			data = json.load(response)
	except (OSError, ValueError, http.client.HTTPException) as error:
		log.info("Name lockup for %s failed: %s", barcode, error)
		return None

	name = name_from_response(data)
	log.info("Name lookup for %s: %r", barcode, name)
	return name

def name_from_response(data: object) -> str | None:
	"""Build a display name like "Progresso Beef & Vegetable Soup 18.5 oz." from an API response."""
	if not isinstance(data, dict) or data.get("status") != 1:
		return None
	product = data.get("product")
	if not isinstance(product, dict):
		return None

	name = _clean_text(product.get("product_name"))
	if not name:
		return None
	# "brands" can list several ("Nutella, Ferrero"); the first is the one people recognize.
	brand = _clean_text(product.get("brands")).split(",")[0].strip()
	quantity = _clean_text(product.get("quantity"))

	parts = []
	if brand and brand.lower() not in name.lower():
		parts.append(brand)
	parts.append(name)
	if quantity and quantity.lower() not in name.lower():
		parts.append(quantity)
	return " ".join(parts)[:MAX_NAME_LENGTH].rstrip()

def _clean_text(value: object) -> str:
	"""Collapse whitespace in a string; anything that isn't a string becomes ""."""
	return " ".join(value.split()) if isinstance(value, str) else ""