"""Owner-only settings and scan controls for The Watch Edit."""

import asyncio
import base64
import binascii
import hmac
import json
import os
import re
import secrets
import time
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse

from lib.accounts import load_accounts
from lib.affiliate import PROVIDERS, resolve_product, token_for
from lib.catalog_identity import dealloot_candidates, section_for
from lib.settings import StorageError, valid_alert_url

NO_CACHE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
VISIBILITY_COOKIE = "watch_edit_admin"
VISIBILITY_TTL = 8 * 3600
VISIBILITY_KEY = secrets.token_bytes(32)
DEALLOOT_CATALOG = "https://dealloot.duckdns.org/api/catalogue"


def admin_credentials():
    password = os.getenv("WATCH_ADMIN_PASSWORD")
    if not password:
        return None
    user = os.getenv("WATCH_ADMIN_ID") or os.getenv("WATCH_ADMIN_USER") or "admin"
    return f"{user}:{password}".encode()


def visibility_signature(expires, credentials):
    return hmac.digest(VISIBILITY_KEY, str(expires).encode() + b":" + credentials, "sha256").hex()


def denied(request):
    expected = admin_credentials()
    if expected is None:
        return JSONResponse({"error": "Control room is disabled"}, status_code=404, headers=NO_CACHE)
    scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
    try:
        entered = base64.b64decode(encoded, validate=True) if scheme.lower() == "basic" else b""
    except (ValueError, binascii.Error):
        entered = b""
    if not hmac.compare_digest(entered, expected):
        return JSONResponse({"error": "Admin sign-in required"}, status_code=401, headers={
            **NO_CACHE, "WWW-Authenticate": 'Basic realm="The Watch Edit Control Room", charset="UTF-8"',
        })


def error(message, status):
    return JSONResponse({"error": message}, status_code=status, headers=NO_CACHE)


def check_write(request):
    return denied(request) or (None if request.headers.get("x-watch-admin") == "control-room"
                               else error("Open the Control Room to make changes", 403))


def status_for(collection):
    settings = collection.settings
    try:
        accounts = [{"label": account.label, "proxySet": bool(account.proxy)} for account in collection.accounts()]
    except ValueError:
        accounts = []
    running = bool(collection.task and not collection.task.done())
    next_check = datetime.fromtimestamp(collection.last_started + collection.interval(), timezone.utc).isoformat() if collection.last_started else None
    return {
        "accounts": accounts, "providers": list(settings.get("providers", {})), "revision": settings.get("revision"),
        "pincode": settings.get("pincode", os.getenv("CHECK_PINCODE", "110001")),
        "intervalHours": settings.get("intervalHours", 1), "intervalMinutes": collection.interval() // 60,
        "conversionMinutes": collection.conversion_interval() // 60, "conversionEnabled": settings.get("conversionEnabled", True),
        "paused": settings.get("paused", False),
        "showUnverified": settings.get("showUnverified") is True,
        "telegramUrl": (settings["telegramUrl"] if "telegramUrl" in settings else os.getenv("ALERT_TELEGRAM_URL", "")) or "",
        "whatsappUrl": (settings["whatsappUrl"] if "whatsappUrl" in settings else os.getenv("ALERT_WHATSAPP_URL", "")) or "",
        "storageReady": collection.store.available and not collection.storage_error,
        "checkIssue": collection.check_issue(),
        "configured": collection.configured(), "running": running, "progress": collection.progress if running else {},
        "lastRun": collection.report, "lastCheckedAt": collection.updated_at, "nextEligibleAt": next_check,
        "availableOffers": collection.available_counts(),
        "total": len(collection.candidates()), "environmentAccounts": "accounts" not in settings,
        "catalogImportReady": collection.store.available and not collection.catalog_storage_error,
        "primaryProvider": next(iter(settings.get("providers", {})), None),
        "providerChecks": {name: {key: value for key, value in status.items() if key != "revision"}
                           for name, status in collection.provider_checks.items()
                           if name in settings.get("providers", {}) and status.get("revision") == settings.get("affiliateRevision")},
        "affiliate": {**collection.link_report, "converted": len(collection.current_links()),
                      "current": sum(collection.link_versions.get(lid) == settings.get("affiliateRevision")
                                     for lid in collection.current_links())},
        "affiliateRunning": collection.single_conversion.locked() or bool(collection.link_task and not collection.link_task.done()),
        "bulkRunning": bool(collection.link_task and not collection.link_task.done()),
    }


def updated_settings(body, collection):
    pincode = body.get("pincode")
    minutes = body.get("intervalMinutes")
    if minutes is None and type(body.get("intervalHours")) is int:
        minutes = body["intervalHours"] * 60
    conversion_minutes = body.get("conversionMinutes", collection.conversion_interval() // 60)
    conversion_enabled = body.get("conversionEnabled", collection.settings.get("conversionEnabled", True))
    paused = body.get("paused")
    show_unverified = body.get("showUnverified", collection.settings.get("showUnverified", False))
    if not isinstance(pincode, str) or not re.fullmatch(r"[1-9][0-9]{5}", pincode):
        raise ValueError("Enter a six-digit delivery PIN")
    if type(minutes) is not int or not 5 <= minutes <= 1440 or minutes % 5:
        raise ValueError("Choose a catalog check interval from 5 to 1,440 minutes in 5-minute steps")
    if type(conversion_minutes) is not int or not 15 <= conversion_minutes <= 1440 or conversion_minutes % 15:
        raise ValueError("Choose a conversion interval from 15 to 1,440 minutes in 15-minute steps")
    if type(paused) is not bool or type(conversion_enabled) is not bool:
        raise ValueError("Choose whether scheduled checks and conversion are enabled")
    if type(show_unverified) is not bool:
        raise ValueError("Choose whether the storefront shows unverified watches")
    alert_urls = {}
    for field, kind, label in (
        ("telegramUrl", "telegram", "Telegram (https://t.me/...)"),
        ("whatsappUrl", "whatsapp", "WhatsApp (https://chat.whatsapp.com/... or https://wa.me/...)"),
    ):
        if field in body:
            raw = body.get(field)
            if not isinstance(raw, str) or len(raw.strip()) > 512:
                raise ValueError(f"Enter a valid {label} link")
            cleaned = raw.strip()
            if cleaned and not valid_alert_url(cleaned, kind):
                raise ValueError(f"Enter a valid {label} link")
            alert_urls[field] = cleaned
        elif field in collection.settings:
            alert_urls[field] = collection.settings[field]
    rows = body.get("accounts")
    if not isinstance(rows, list) or len(rows) > 50 or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Enter up to 50 account rows")
    try:
        previous = collection.accounts()
    except ValueError:
        previous = ()
    records = []
    for row in rows:
        index = row.get("index")
        old = previous[index] if type(index) is int and 0 <= index < len(previous) else None
        records.append({"label": row.get("label"), "cookie": row.get("cookie") or (old.cookie if old else ""),
                        "proxy": row.get("proxy") or (old.proxy if old and not row.get("clearProxy") else None)})
    accounts = load_accounts({"FK_ACCOUNTS": json.dumps(records)})
    before_providers = collection.settings.get("providers", {})
    entries = body.get("providers")
    if not isinstance(entries, dict) or not entries.keys() <= set(PROVIDERS):
        raise ValueError("Choose a supported affiliate provider")
    providers = {}
    for name, token in entries.items():
        if not isinstance(token, str):
            raise ValueError("Enter a provider token")
        if token:
            providers[name] = token_for(name, token)
        elif name in before_providers:
            providers[name] = before_providers[name]
        else:
            raise ValueError("Enter the " + name + " token")
    primary = body.get("primaryProvider")
    if primary is not None:
        if not isinstance(primary, str) or primary not in providers:
            raise ValueError("Choose an enabled primary converter")
        providers = {primary: providers[primary], **providers}
    return {
        "accounts": [{"label": a.label, "cookie": a.cookie, "proxy": a.proxy} for a in accounts],
        "providers": providers, "pincode": pincode, "intervalMinutes": minutes,
        "conversionMinutes": conversion_minutes, "conversionEnabled": conversion_enabled, "paused": paused,
        "showUnverified": show_unverified,
        **alert_urls,
        "revision": uuid4().hex, "affiliateRevision": collection.settings.get("affiliateRevision")
        if list(before_providers.items()) == list(providers.items()) else uuid4().hex,
    }


def install_admin(app, get_collection, assets):
    @app.get("/api/admin/visibility")
    async def visibility(request: Request):
        credentials = admin_credentials()
        expiry, _, signature = request.cookies.get(VISIBILITY_COOKIE, "").partition(".")
        visible = bool(credentials and re.fullmatch(r"[0-9]{1,12}", expiry)
                       and re.fullmatch(r"[0-9a-f]{64}", signature)
                       and int(expiry) >= time.time()
                       and hmac.compare_digest(signature, visibility_signature(expiry, credentials)))
        return JSONResponse({"visible": visible}, headers=NO_CACHE)

    @app.get("/admin")
    @app.get("/admin/")
    async def page(request: Request):
        blocked = denied(request)
        if blocked:
            return blocked
        response = FileResponse(assets / "index.html", headers=NO_CACHE)
        expires = int(time.time()) + VISIBILITY_TTL
        response.set_cookie(VISIBILITY_COOKIE, f"{expires}.{visibility_signature(expires, admin_credentials())}",
                            max_age=VISIBILITY_TTL, httponly=True, secure=request.url.scheme == "https" or bool(os.getenv("RENDER")),
                            samesite="strict")
        return response

    @app.get("/admin/{asset}")
    async def asset(request: Request, asset: str):
        blocked = denied(request)
        if blocked:
            return blocked
        if asset not in {"control.js", "control.css"}:
            return error("Page not found", 404)
        return FileResponse(assets / asset, headers=NO_CACHE)

    @app.get("/api/admin/settings")
    async def settings(request: Request):
        return denied(request) or JSONResponse(status_for(get_collection()), headers=NO_CACHE)

    @app.put("/api/admin/settings")
    async def save(request: Request):
        blocked = check_write(request)
        if blocked:
            return blocked
        raw = await request.body()
        if len(raw) > 1024 * 1024:
            return error("Settings are too large", 413)
        try:
            body = json.loads(raw)
        except (UnicodeError, ValueError):
            return error("Settings must be valid JSON", 400)
        if not isinstance(body, dict):
            return error("Settings must be an object", 400)
        collection = get_collection()
        async with collection.lock:
            if body.get("revision") != collection.settings.get("revision"):
                return error("Settings changed. Reload this page and try again.", 409)
            if collection.storage_error:
                return error("Restore the settings connection before editing", 503)
            try:
                settings = updated_settings(body, collection)
                await collection.store.exchange("settings", settings)
            except StorageError as exc:
                return error(str(exc), 503)
            except ValueError as exc:
                return error(str(exc), 400)
            collection.settings = settings
        return JSONResponse(status_for(collection), headers=NO_CACHE)

    @app.post("/api/admin/catalog-import")
    async def catalog_import(request: Request):
        blocked = check_write(request)
        if blocked:
            return blocked
        collection = get_collection()
        if not collection.store.available or collection.catalog_storage_error:
            return error("Connect persistent catalog storage before importing watches.", 503)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 65536:
                return error("Import is too large.", 413)
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            return error("Import must be valid JSON.", 400)
        if not isinstance(body, dict) or not isinstance(body.get("links"), str):
            return error("Paste one Flipkart link per line.", 400)
        lines = [(number, link.strip()) for number, link in enumerate(body["links"].splitlines(), 1) if link.strip()]
        if not 1 <= len(lines) <= 100:
            return error("Enter between 1 and 100 links per import.", 400)
        async with httpx.AsyncClient(timeout=4, follow_redirects=False, trust_env=False) as client:
            slots = asyncio.Semaphore(8)

            async def resolve_line(number, link):
                try:
                    async with slots, asyncio.timeout(5):
                        item = await resolve_product(client, link) if len(link) <= 4096 else None
                except (httpx.HTTPError, TimeoutError, ValueError):
                    return number, None, "Link could not be resolved. Try the direct Flipkart URL."
                if not item or not item[0].startswith("WAT") or len(item[1]) > 40:
                    return number, None, "Use a Flipkart watch link with an exact listing ID (lid)."
                pid, lid, _ = item
                return number, {"productId": pid, "listingId": lid, "title": f"Watch {pid}", "imported": True}, None

            results = await asyncio.gather(*(resolve_line(number, link) for number, link in lines))
        candidates = [(line, item) for line, item, issue in results if item]
        rejected = [{"line": line, "reason": issue} for line, item, issue in results if issue]
        try:
            added, duplicates = await collection.import_products(candidates)
        except StorageError as exc:
            return error(str(exc), 503)
        except ValueError as exc:
            return error(str(exc), 400)
        return JSONResponse({"added": len(added), "duplicates": duplicates, "rejected": rejected,
                             "total": len(collection.watches())}, headers=NO_CACHE)

    @app.post("/api/admin/dealloot-import")
    async def dealloot_import(request: Request):
        blocked = check_write(request)
        if blocked:
            return blocked
        collection = get_collection()
        if not collection.store.available or collection.catalog_storage_error:
            return error("Connect persistent catalog storage before importing products.", 503)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 4096:
                return error("Import request is too large.", 413)
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            return error("Enter your DealLoot sign-in details.", 400)
        user = body.get("username") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        if not all(isinstance(value, str) and 0 < len(value) <= 512 for value in (user, password)) or ":" in user:
            return error("Enter your DealLoot sign-in details.", 400)
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
                response = await client.get(DEALLOOT_CATALOG, auth=httpx.BasicAuth(user, password))
            if response.status_code in (401, 403):
                return error("DealLoot rejected the sign-in details.", 422)
            response.raise_for_status()
            source = response.json()
            rows = source.get("matches") if isinstance(source, dict) else None
            if not isinstance(rows, list) or any(not isinstance(row, dict) or type(row.get("priority")) is not bool for row in rows):
                return error("DealLoot did not return the authenticated catalog.", 502)
        except (httpx.HTTPError, ValueError):
            return error("Could not read the DealLoot catalog. Try again.", 502)
        candidates, skipped = dealloot_candidates(rows)
        try:
            added, duplicates = await collection.import_products(candidates)
        except StorageError as exc:
            return error(str(exc), 503)
        except ValueError as exc:
            return error(str(exc), 400)
        return JSONResponse({"added": len(added), "duplicates": len(duplicates), **skipped,
                             "sections": dict(Counter(section_for(item) for item in added))}, headers=NO_CACHE)

    @app.post("/api/admin/scan")
    async def scan(request: Request):
        blocked = check_write(request)
        if blocked:
            return blocked
        collection = get_collection()
        if not collection.configured():
            return error("Add a working Flipkart account before checking", 503)
        return JSONResponse({"status": await collection.start(manual=True)}, status_code=202, headers=NO_CACHE)

    @app.post("/api/admin/affiliate")
    async def affiliate(request: Request):
        blocked = check_write(request)
        if blocked:
            return blocked
        collection = get_collection()
        if collection.storage_error or not collection.store.available or not collection.settings.get("providers"):
            return error("Save at least one affiliate converter before converting links.", 503)
        raw = await request.body()
        if not raw:
            return JSONResponse({"status": collection.start_links()}, status_code=202, headers=NO_CACHE)
        if len(raw) > 8192:
            return error("Conversion request is too large.", 413)
        try:
            data = json.loads(raw)
            mode = data.get("mode") if isinstance(data, dict) else None
            if mode == "test":
                provider = data.get("provider")
                if not isinstance(provider, str) or provider not in PROVIDERS:
                    return error("Choose a saved converter to test.", 400)
                return JSONResponse(await collection.test_converter(provider), headers=NO_CACHE)
            if mode == "stop":
                collection.stop_conversion = True
                return JSONResponse({"status": "stopping"}, status_code=202, headers=NO_CACHE)
            if mode in ("pending", "all"):
                return JSONResponse({"status": collection.start_links(force=mode == "all",
                                    primary_only=mode == "all" and data.get("primaryOnly") is True)},
                                    status_code=202, headers=NO_CACHE)
            link = data.get("source") if mode == "single" else None
            if not isinstance(link, str) or not 1 <= len(link.strip()) <= 4096:
                return error("Enter a product URL or choose a bulk conversion.", 400)
            return JSONResponse(await collection.replace_link(link.strip()), headers=NO_CACHE)
        except StorageError as exc:
            return error(str(exc), 503)
        except ValueError as exc:
            return error(str(exc), 400)
        except (TimeoutError, httpx.HTTPError):
            return error("The link could not be resolved in time. Try again.", 502)
