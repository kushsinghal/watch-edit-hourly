"""Direct, signed-in verification for the independent watch catalog."""

import html
import json
import math
import re
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from lib.catalog_identity import valid_catalog_pid


PAGE_FETCH = "https://www.flipkart.com/api/4/page/fetch"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "X-User-Agent": f"{USER_AGENT} FKUA/website/42/website/Desktop",
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://www.flipkart.com",
}
CASHBACK = re.compile(r"([\d,]+(?:\.\d+)?)\s*super\s?coins?\s+(?:cashback|back)", re.I)
EARN = re.compile(r"(?:earn|get|claim)\s+([\d,]+(?:\.\d+)?)\s*super\s?coins?", re.I)


class CheckUnavailable(Exception):
    """The upstream response cannot establish a current offer."""


class AuthenticationRequired(CheckUnavailable):
    """The dedicated session is missing or expired."""


def _record(value):
    return value if isinstance(value, dict) else {}


def _positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _seller(node):
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if "seller_title" in key:
                    label = _record(_record(value).get("value")).get("label_0")
                    text = _record(_record(label).get("value")).get("text")
                    if isinstance(text, str) and text.strip():
                        return html.unescape(text).strip()
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)
    return None


def _image(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and (parsed.hostname or "").endswith(".flixcart.com")
                and parsed.username is None and parsed.password is None):
            return value.replace("/1500/1500/", "/400/400/")
    except ValueError:
        pass
    return None


WATCH_DETAILS = {
    "water resistance": "water", "water resistance depth": "water",
    "case diameter": "diameter", "case size": "diameter",
    "glass type": "glass", "dial glass material": "glass", "crystal": "glass",
    "movement": "movement", "movement type": "movement",
    "strap material": "strap", "band material": "strap",
    "case shape": "shape", "dial shape": "shape", "watch type": "type",
}


def product_metadata(schema):
    images = schema.get("image")
    images = images if isinstance(images, list) else [images]
    gallery = list(dict.fromkeys(image for value in images[:8]
                                 if (image := _image(_record(value).get("url") or _record(value).get("contentUrl") or value))))
    raw_specs = schema.get("additionalProperty")
    properties = raw_specs if isinstance(raw_specs, list) else []
    specs = {}
    for entry in properties:
        row = _record(entry)
        name, value = row.get("name"), row.get("value")
        key = WATCH_DETAILS.get(name.casefold().strip()) if isinstance(name, str) else None
        if key and isinstance(value, str) and 0 < len(value.strip()) <= 80:
            specs[key] = html.unescape(value).strip()
    return gallery, specs


def parse_offer(body, candidate, pincode):
    """Publish only the exact signed-in listing and its own benefit widget."""
    if _record(body.get("SESSION")).get("isLoggedIn") is not True:
        raise AuthenticationRequired("Dedicated Flipkart session is not signed in")

    response = _record(body.get("RESPONSE"))
    page = _record(response.get("pageData"))
    context = _record(page.get("pageContext"))
    events = _record(_record(context.get("fdpEventTracking")).get("events"))
    psi = _record(events.get("psi"))
    listing = _record(psi.get("pls"))
    pricing = _record(psi.get("ppd"))
    pid = candidate["productId"]
    lid = listing.get("listingId") or context.get("listingId")
    requested_lid = candidate.get("listingId")
    if not isinstance(lid, str) or not re.fullmatch(r"LST" + re.escape(pid) + r"[A-Z0-9]+", lid):
        return None
    if requested_lid and lid != requested_lid:
        return None
    if listing.get("availabilityStatus") != "IN_STOCK" or listing.get("isAvailable") is not True:
        return None

    slots = response.get("slots")
    if not isinstance(slots, list):
        return None
    benefits = [slot for slot in slots if "ADDITIONAL_BENEFITS" in str(
        _record(_record(slot).get("widget")).get("widgetName", "")
    ).upper()]
    benefit_text = json.dumps(benefits)
    match = CASHBACK.search(benefit_text) or EARN.search(benefit_text)
    price = pricing.get("finalPrice")
    if not match or not _positive(price):
        return None
    coins = float(match.group(1).replace(",", ""))
    percent = round(coins / price * 100, 2)
    if not _positive(coins) or percent < 45:
        return None
    seller = _seller(slots)
    if not seller or re.sub(r"\s+", "", seller).casefold() == "titancompanyltd":
        return None

    seo = _record(page.get("seoData"))
    schemas = seo.get("schema")
    schema = next((_record(value) for value in schemas if _record(value).get("@type") == "Product"),
                  _record(schemas[0])) if isinstance(schemas, list) and schemas else {}
    title = schema.get("name") or candidate.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    image = _record(seo.get("seo")).get("ogImage")
    gallery, specs = product_metadata(schema)
    mrp = pricing.get("mrp")
    return {
        "id": lid,
        "title": html.unescape(title).strip(),
        "seller": seller,
        "price": price,
        "mrp": mrp if _positive(mrp) else None,
        "coins": coins,
        "pct": percent,
        "image": _image(image),
        "gallery": gallery,
        "specs": specs,
        "url": "https://www.flipkart.com/product/p/itme?" + urlencode({"pid": pid, "lid": lid}),
        "verifiedAt": datetime.now(timezone.utc).isoformat(),
    }


async def check(client, candidate, pincode):
    pid = candidate.get("productId")
    lid = candidate.get("listingId")
    if not valid_catalog_pid(pid):
        raise ValueError("Expected a supported catalog product ID")
    if lid and (not isinstance(lid, str) or not re.fullmatch(r"LST" + re.escape(pid) + r"[A-Z0-9]+", lid)):
        raise ValueError("Listing does not belong to the product")
    if not isinstance(pincode, str) or not re.fullmatch(r"[1-9][0-9]{5}", pincode):
        raise ValueError("Expected a six-digit delivery pincode")
    query = {"pid": pid}
    if lid:
        query["lid"] = lid
    payload = {
        "pageUri": "/product/p/itme?" + urlencode(query),
        "pageContext": {"fetchSeoData": True},
        "locationContext": {"pincode": pincode},
    }
    try:
        result = await client.post(PAGE_FETCH, headers=HEADERS, json=payload)
    except Exception as exc:
        raise CheckUnavailable("Flipkart request failed") from exc
    if result.status_code in (401, 431):
        raise AuthenticationRequired("Dedicated Flipkart session was rejected")
    if result.status_code == 404:
        return None
    if result.status_code != 200:
        raise CheckUnavailable(f"Flipkart returned HTTP {result.status_code}")
    try:
        body = result.json()
    except (ValueError, TypeError) as exc:
        raise CheckUnavailable("Flipkart returned invalid JSON") from exc
    if not isinstance(body, dict):
        raise CheckUnavailable("Flipkart returned an invalid response")
    return parse_offer(body, candidate, pincode)
