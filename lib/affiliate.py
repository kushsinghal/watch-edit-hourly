"""Convert shop links through configured affiliate providers."""

import re
from urllib.parse import parse_qs, quote, unquote_plus, urlencode, urlsplit

import httpx

PROVIDERS = ("DealLoot API", "Sankmo", "ExtraPe", "EarnKaro")
HOSTS = {"Sankmo": {"fkrt.site"}, "ExtraPe": {"fkrt.co", "extp.in"}, "EarnKaro": {"fktr.in", "ekaro.in"}}
SHORT_HOSTS = set().union(*HOSTS.values()) | {"fkrt.it", "fkrt.in", "fkrtt.in", "fkrt.cc", "earnly.in", "bitli.in"}
PRODUCT_HOSTS = {"flipkart.com", "www.flipkart.com", "dl.flipkart.com", "m.flipkart.com", "1.www.flipkart.com"}
DEALLOOT_CONVERT = "https://dealloot.onrender.com/api/public/v1/convert"
LINK = re.compile(r"https://[^\s<>\"'\\,)]+")
ACCESS_TOKEN = re.compile(r"\baccessToken[\s\"']*[:=]\s*[\"']?([A-Za-z0-9._~+/=-]+)")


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
            if re.fullmatch(r"WAT[A-Z0-9]{13}", pid) and re.fullmatch(r"LST" + pid + r"[A-Z0-9]+", lid):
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
        response.raise_for_status()
        payload = response.json()
    elif provider == "Sankmo":
        response = await client.post("https://sankmo.in/api/convertMunafaLinks", data={"text": link}, headers=auth)
        response.raise_for_status()
        payload = response.json().get("convertedText")
    elif provider == "EarnKaro":
        response = await client.post("https://ekaro-api.affiliaters.in/api/converter/public",
                                     json={"deal": link, "convert_option": "convert_only"}, headers=auth)
        response.raise_for_status()
        payload = response.json().get("data")
    else:
        response = await client.get("https://www.extrape.com/extension-handler/convertText",
                                    params={"inputText": quote(link, safe=""), "imageUrl": "",
                                            "postonTg": "false", "browserType": "chrome"},
                                    headers={"accessToken": token})
        response.raise_for_status()
        payload = response.json()
    raw = unquote_plus(payload) if isinstance(payload, str) and "https%3A" in payload else str(payload)
    allowed = HOSTS.get(provider, SHORT_HOSTS | PRODUCT_HOSTS)
    candidates = {value.rstrip(".") for value in LINK.findall(raw.replace("\\/", "/"))
                  if valid_short_link(value) and urlsplit(value).hostname in allowed}
    if len(candidates) != 1:
        return None
    result = candidates.pop()
    return result if await verify(client, result, pid, lid) else None
