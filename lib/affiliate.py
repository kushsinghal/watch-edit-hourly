"""Convert shop links through configured affiliate providers."""

import re
from urllib.parse import parse_qs, quote, urlsplit

import httpx

PROVIDERS = ("Sankmo", "ExtraPe", "EarnKaro")
HOSTS = {"Sankmo": {"fkrt.site"}, "ExtraPe": {"fkrt.co", "extp.in"}, "EarnKaro": {"fktr.in", "ekaro.in"}}
SHORT_HOSTS = set().union(*HOSTS.values()) | {"fkrt.it", "fkrt.in", "fkrtt.in", "fkrt.cc", "earnly.in", "bitli.in"}
PRODUCT_HOSTS = {"flipkart.com", "www.flipkart.com", "dl.flipkart.com", "m.flipkart.com", "1.www.flipkart.com"}
LINK = re.compile(r"https://[^\s<>\"'\\,)]+")
ACCESS_TOKEN = re.compile(r"\baccessToken[\s\"']*[:=]\s*[\"']?([A-Za-z0-9._~+/=-]+)")


def token_for(provider, raw):
    value = raw.strip().strip("\"'")
    match = ACCESS_TOKEN.search(value) if provider in ("Sankmo", "ExtraPe") else None
    if match:
        value = match[1]
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,4000}", value):
        raise ValueError("Enter a valid " + provider + " token")
    return value


def valid_short_link(link):
    try:
        url = urlsplit(link) if isinstance(link, str) else None
        return bool(url and url.scheme == "https" and url.hostname in set().union(*HOSTS.values())
                    and url.port in (None, 443) and not url.username and not url.password)
    except ValueError:
        return False


async def verify(client, link, pid, lid):
    for _ in range(7):
        url = urlsplit(link)
        if url.scheme != "https" or url.username or url.password or url.port not in (None, 443):
            return False
        if url.hostname in PRODUCT_HOSTS:
            query = parse_qs(url.query)
            return query.get("pid", [pid]) == [pid] and query.get("lid") == [lid] and bool(query.get("affid"))
        if url.hostname not in SHORT_HOSTS:
            return False
        async with client.stream("GET", link) as response:
            if not response.has_redirect_location:
                return False
            link = str(response.url.join(response.headers["location"]))
    return False


async def convert(client, provider, token, link, pid, lid):
    auth = {"Authorization": "Bearer " + token}
    if provider == "Sankmo":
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
    candidates = {value.rstrip(".") for value in LINK.findall(str(payload).replace("\\/", "/"))
                  if valid_short_link(value) and urlsplit(value).hostname in HOSTS[provider]}
    if len(candidates) != 1:
        return None
    result = candidates.pop()
    return result if await verify(client, result, pid, lid) else None
