"""Independent watch collection. Only the authenticated hourly trigger checks Flipkart."""

import asyncio
import hmac
import json
import logging
import math
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from lib.accounts import AccountPool, AccountSettingsError, load_accounts
from lib.admin import install_admin
from lib.affiliate import convert
from lib.flipkart import AuthenticationRequired, CheckUnavailable, check
from lib.settings import Store, StorageError

ROOT = Path(__file__).resolve().parent
WATCHES = json.loads((ROOT / "data/watches.json").read_text(encoding="utf-8-sig"))
BRANDS = sorted({watch["brand"] for watch in WATCHES if watch.get("brand")}, key=len, reverse=True)
logger = logging.getLogger("watch_edit")


def catalog_image(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and (url.hostname or "").endswith(".flixcart.com")
                and url.username is None and url.password is None):
            return value.replace("/1500/1500/", "/400/400/")
    except ValueError:
        pass
    return None


def catalog_row(candidate):
    pid, lid, title = candidate.get("productId"), candidate.get("listingId"), candidate.get("title")
    if (not isinstance(pid, str) or not re.fullmatch(r"WAT[A-Z0-9]{13}", pid)
            or not isinstance(lid, str) or not re.fullmatch(r"LST" + re.escape(pid) + r"[A-Z0-9]+", lid)
            or not isinstance(title, str) or not title.strip()):
        return None
    brand = next((brand for brand in BRANDS if re.search(r"\b" + re.escape(brand) + r"\b", title, re.I)), None)
    return {
        "id": lid, "productId": pid, "title": title.strip(), "brand": brand or candidate.get("brand"),
        "image": catalog_image(candidate.get("image")),
        "url": "https://www.flipkart.com/product/p/itme?" + urlencode({"pid": pid, "lid": lid}),
        "offerStatus": "unverified", "price": None, "mrp": None, "coins": None,
        "pct": None, "verifiedAt": None, "seller": None,
    }


def verified_values(offer, now):
    try:
        checked_at = datetime.fromisoformat(offer.get("verifiedAt", ""))
        if checked_at.tzinfo is None or not now - timedelta(minutes=75) <= checked_at <= now + timedelta(seconds=60):
            return None
    except (TypeError, ValueError):
        return None
    values = [offer.get("price"), offer.get("coins")]
    if not all(type(value) in (int, float) and math.isfinite(value) and value > 0 for value in values):
        return None
    percent = round(offer["coins"] / offer["price"] * 100, 2)
    seller = offer.get("seller")
    if percent < 45 or not isinstance(seller, str) or not seller.strip():
        return None
    mrp = offer.get("mrp")
    return {
        "offerStatus": "verified", "price": offer["price"], "coins": offer["coins"],
        "pct": percent, "mrp": mrp if type(mrp) in (int, float) and math.isfinite(mrp) and mrp > 0 else None,
        "verifiedAt": checked_at.isoformat(), "seller": seller.strip(),
    }


class Collection:
    def __init__(self):
        self.items = []
        self.updated_at = None
        self.last_started = None
        self.task = None
        self.lock = asyncio.Lock()
        self.report = {}
        self.progress = {}
        self.settings = {}
        self.store = Store()
        self.storage_error = False

    def accounts(self):
        if "accounts" in self.settings:
            return load_accounts({"FK_ACCOUNTS": json.dumps(self.settings["accounts"])})
        return load_accounts()

    def interval(self):
        return self.settings.get("intervalHours", 1) * 3600

    async def restore(self):
        if not self.store.available:
            return
        try:
            self.settings = await self.store.exchange("settings") or {}
            snapshot = await self.store.exchange("snapshot") or {}
            self.items = snapshot.get("items", [])
            self.report = snapshot.get("report", {})
            self.last_started = snapshot.get("lastStarted")
            self.updated_at = snapshot.get("updatedAt")
        except StorageError:
            self.storage_error = True

    def configured(self):
        try:
            return bool(not self.storage_error and self.accounts())
        except AccountSettingsError:
            return False

    async def start(self, *, manual=False):
        async with self.lock:
            if self.task and not self.task.done():
                return "running"
            if not manual and self.settings.get("paused"):
                return "paused"
            if not manual and self.last_started is not None and time.time() - self.last_started < self.interval() - 60:
                return "already_checked_this_hour" if self.interval() == 3600 else "waiting_for_schedule"
            self.last_started = time.time()
            self.progress = {"checked": 0, "errors": 0, "eligible": 0}
            self.task = asyncio.create_task(self.scan())
            return "started"

    async def scan(self):
        started = time.monotonic()
        offers, errors = [], 0
        completed = 0
        next_index = 0
        stop = asyncio.Event()
        settings = self.settings
        providers = settings.get("providers", {})
        pincode = settings.get("pincode", os.getenv("CHECK_PINCODE", "110001"))
        cached = {item["id"]: item for item in self.items}
        conversion_lock = asyncio.Lock()
        unavailable_providers = set()
        provider_errors = 0

        async def affiliate_link(client, candidate, item):
            nonlocal provider_errors
            old = cached.get(item["id"], {})
            if old.get("affiliateRevision") == settings.get("affiliateRevision") and old.get("affiliateUrl"):
                return old["affiliateUrl"]
            async with conversion_lock:
                for provider, token in providers.items():
                    if provider in unavailable_providers:
                        continue
                    try:
                        link = await convert(client, provider, token, item["url"], candidate["productId"], item["id"])
                        if link:
                            return link
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code in (401, 403, 429):
                            unavailable_providers.add(provider)
                    except (httpx.HTTPError, ValueError, AttributeError):
                        pass
                provider_errors += 1
                return None

        async def worker(pool, client):
            nonlocal next_index, completed, errors
            while next_index < len(WATCHES) and not stop.is_set():
                candidate = WATCHES[next_index]
                next_index += 1
                try:
                    item = await pool.check(candidate, pincode)
                    completed += 1
                    if item:
                        item["image"] = item["image"] or candidate.get("image")
                        item["brand"] = candidate.get("brand")
                        if providers:
                            item["affiliateUrl"] = await affiliate_link(client, candidate, item)
                            item["affiliateRevision"] = settings.get("affiliateRevision")
                        offers.append(item)
                except AuthenticationRequired:
                    errors += 1
                    stop.set()
                except CheckUnavailable:
                    errors += 1
                    # Rejections should end the pass before further load accumulates.
                    if errors >= 5:
                        stop.set()
                self.progress = {"checked": completed, "errors": errors, "eligible": len(offers)}

        status = "complete"
        try:
            async with (AccountPool(self.accounts(), verifier=check, client_factory=httpx.AsyncClient) as pool,
                        httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False) as client):
                async with asyncio.timeout(780):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(worker(pool, client))
                        group.create_task(worker(pool, client))
            if stop.is_set() or errors:
                status = "partial"
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            # Credentials and response bodies never enter the log or public response.
            logger.warning("Watch refresh stopped (%s)", type(exc).__name__)
            status = "failed"
        finally:
            self.report = {"status": status, "checked": completed, "errors": errors,
                           "eligible": len(offers), "affiliateErrors": provider_errors,
                           "seconds": round(time.monotonic() - started, 1)}
        # Publish one complete snapshot. Failed or unchecked offers disappear from the collection.
        self.items = sorted(offers, key=lambda item: (-item["pct"], item["price"], item["id"]))
        self.updated_at = datetime.now(timezone.utc).isoformat() if completed else None
        if self.store.available:
            try:
                await self.store.exchange("snapshot", {"items": self.items, "report": self.report,
                                          "lastStarted": self.last_started, "updatedAt": self.updated_at})
            except StorageError:
                logger.warning("Could not persist watch snapshot")
        logger.info("Watch refresh %s", json.dumps(self.report))

    def public(self):
        now = datetime.now(timezone.utc)
        offers = {item.get("id"): item for item in self.items}
        items = []
        for candidate in WATCHES:
            row = catalog_row(candidate)
            if row is None:
                continue
            offer = offers.get(row["id"])
            values = verified_values(offer, now) if offer else None
            if values:
                row.update(values)
                row["image"] = catalog_image(offer.get("image")) or row["image"]
                if offer.get("affiliateRevision") == self.settings.get("affiliateRevision") and self.settings.get("providers"):
                    row["url"] = offer.get("affiliateUrl")
                    row["affiliate"] = bool(row["url"])
            if self.settings.get("providers") and not row.get("affiliate"):
                row["url"] = None
            items.append(row)
        status = "ready" if self.configured() else "not_configured"
        if self.task and not self.task.done():
            status = "refreshing"
        return {"items": items, "updatedAt": self.updated_at, "status": status,
                "total": len(items), "verifiedCount": sum(item["offerStatus"] == "verified" for item in items)}


collection = Collection()


@asynccontextmanager
async def lifespan(app):
    await collection.restore()
    yield
    if collection.task and not collection.task.done():
        collection.task.cancel()
        try:
            await collection.task
        except asyncio.CancelledError:
            pass


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' https://*.flixcart.com; "
        "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    return response


@app.get("/api/health")
async def health():
    return {"ok": True, "configured": collection.configured()}


@app.get("/api/deals")
async def deals():
    return JSONResponse(collection.public(), headers={"Cache-Control": "public, max-age=60"})


def authorized(request):
    secret = os.getenv("REFRESH_SECRET", "")
    return bool(secret) and hmac.compare_digest(
        request.headers.get("authorization", "").encode(), ("Bearer " + secret).encode()
    )


@app.post("/api/refresh")
async def refresh(request: Request):
    if not authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    if not collection.configured():
        return JSONResponse({"error": "Valid dedicated Flipkart account settings are required"}, status_code=503)
    return JSONResponse({"status": await collection.start()}, status_code=202)


@app.get("/api/refresh")
async def refresh_status(request: Request):
    if not authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return {"running": bool(collection.task and not collection.task.done()), "lastRun": collection.report}


install_admin(app, lambda: collection, ROOT / "admin", len(WATCHES))
app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="storefront")
