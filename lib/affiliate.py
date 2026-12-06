"""Convert shop links through configured affiliate providers."""

import html
import re
from urllib.parse import parse_qs, quote, unquote_plus, urlencode, urlsplit

import httpx

from lib.catalog_identity import valid_catalog_pid

PROVIDERS = ("DealLoot API", "Sankmo", "ExtraPe", "EarnKaro")
HOSTS = {"Sankmo": {"fkrt.site"}, "ExtraPe": {"fkrt.co", "extp.in"}, "EarnKaro": {"fktr.in", "ekaro.in"}}
SHORT_HOSTS = set().union(*HOSTS.values()) | {"fkrt.it", "fkrt.in", "fkrtt.in", "fkrt.cc", "earnly.in", "bitli.in"}
PRODUCT_HOSTS = {"flipkart.com", "www.flipkart.com", "dl.flipkart.com", "m.flipkart.com", "1.www.flipkart.com"}
DEALLOOT_CONVERT = "https://dealloot.onrender.com/api/public/v1/convert"
LINK = re.compile(r"https://[^\s<>\"'\\,)]+")
ACCESS_TOKEN = re.compile(r"\baccessToken[\s\"']*[:=]\s*[\"']?([A-Za-z0-9._~+/=-]+)")
LINK_FIELDS = ("shortUrl", "convertedUrl", "shortLink", "converted_url", "short_url", "convertedText", "link", "url")


class ConversionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def http_issue(status):
    if status in (401, 403):
        return ConversionError("auth", "The provider rejected the request. Check the credential or access permissions.")
    if status == 429:
        return ConversionError("limited", "The provider rate-limited this request. Try again later.")
    return ConversionError("provider", f"The provider returned HTTP {status}.")


def reply_text(payload):
    if isinstance(payload, str):
        yield payload
    elif isinstance(payload, list):
        for item in payload[:12]:
            yield from reply_text(item)
    elif isinstance(payload, dict):
        for key in (*LINK_FIELDS, "data", "result"):
            if key in payload:
                yield from reply_text(payload[key])


def token_for(provider, raw):
    value = raw.strip().strip("\"'")
    match = ACCESS_TOKEN.search(value) if provider in ("Sankmo", "ExtraPe") else None
    if match:
        value = match[1]
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    if provider == "DealLoot API" and value.lower().startswith("x-api-key:"):
        value = value.partition(":")[2].strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,4000}", value):
        raise ValueError("Enter a valid " + provider + " token")
    return value


def safe_url(link):
    try:
        url = urlsplit(link) if isinstance(link, str) else None
        if url and url.scheme == "https" and url.port in (None, 443) and not url.username and not url.password:
            return url
    except ValueError:
        pass


def valid_short_link(link):
    url = safe_url(link)
    return bool(url and (url.hostname in SHORT_HOSTS or
                         (url.hostname in PRODUCT_HOSTS and parse_qs(url.query).get("affid"))))


def normal_link(pid, lid):
    return "https://www.flipkart.com/product/p/itme?" + urlencode({"pid": pid, "lid": lid})


async def resolve_product(client, link):
    for _ in range(7):
        url = safe_url(link)
        if not url:
            return None
        if url.hostname in PRODUCT_HOSTS:
            query = parse_qs(url.query)
            pids, lids = query.get("pid", []), query.get("lid", [])
            if len(pids) > 1 or len(lids) != 1:
                return None
            lid = lids[0].upper()
            pid = pids[0].upper() if pids else lid[3:19]
            if valid_catalog_pid(pid) and re.fullmatch(r"LST" + pid + r"[A-Z0-9]+", lid):
                return pid, lid, bool(query.get("affid"))
            return None
        if url.hostname not in SHORT_HOSTS:
            return None
        async with client.stream("GET", link) as response:
            if not response.has_redirect_location:
                return None
            link = str(response.url.join(response.headers["location"]))
    return None


async def verify(client, link, pid, lid):
    return await resolve_product(client, link) == (pid, lid, True)


async def convert(client, provider, token, link, pid, lid):
    auth = {"Authorization": "Bearer " + token}
    if provider == "DealLoot API":
        response = await client.post(DEALLOOT_CONVERT, json={"url": link}, headers={"X-API-Key": token})
    elif provider == "Sankmo":
        response = await client.post("https://sankmo.in/api/convertMunafaLinks", data={"text": link}, headers=auth)
    elif provider == "EarnKaro":
        response = await client.post("https://ekaro-api.affiliaters.in/api/converter/public",
                                     json={"deal": link, "convert_option": "convert_only"}, headers=auth)
    else:
        response = await client.get("https://www.extrape.com/extension-handler/convertText",
                                    params={"inputText": quote(link, safe=""), "imageUrl": "",
                                            "postonTg": "false", "browserType": "chrome"},
                                    headers={"accessToken": token})
    if not response.is_success:
        raise http_issue(response.status_code)
    try:
        payload = response.json()
    except ValueError:
        payload = response.text if response.headers.get("content-type", "").startswith("text/plain") else None
    if isinstance(payload, dict):
        fault = payload.get("errorMessage") or payload.get("error") or payload.get("message") or ""
        message = str(fault).lower()
        if any(term in message for term in ("expired", "unauthorized", "unauthorised", "logged out", "invalid token", "invalid api key", "please login")):
            raise ConversionError("auth", "The provider reports an expired or invalid credential.")
        if any(term in message for term in ("rate limit", "too many requests")):
            raise http_issue(429)
        if payload.get("errorCode") or payload.get("error") or payload.get("success") is False:
            raise ConversionError("provider", "The provider declined the conversion.")
    allowed = HOSTS.get(provider, SHORT_HOSTS) | PRODUCT_HOSTS
    candidates = {}
    for raw in reply_text(payload):
        value = html.unescape(raw.replace("\\/", "/"))
        if re.search(r"https%3a", value, re.I):
            value = unquote_plus(value)
        for match in LINK.findall(value):
            candidate = match.rstrip(".;")
            if valid_short_link(candidate) and urlsplit(candidate).hostname in allowed:
                candidates[candidate] = None
    if not candidates:
        raise ConversionError("no_link", "The provider answered without a supported affiliate link.")
    for candidate in list(candidates)[:3]:
        if await verify(client, candidate, pid, lid):
            return candidate
    raise ConversionError("listing", "The returned link could not be verified for the exact Flipkart seller listing.")
