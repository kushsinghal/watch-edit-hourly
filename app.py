"""Independent watch collection. Scheduled scans and authenticated triggers share the same interval and lock."""

import asyncio
import hashlib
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
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from lib.accounts import AccountPool, AccountSettingsError, load_accounts
from lib.admin import NO_CACHE, denied, install_admin
from lib.affiliate import ConversionError, convert, http_issue, normal_link, resolve_product, valid_short_link
from lib.catalog_identity import HOME_TYPES, SECTIONS, classification_for, section_for, valid_catalog_pid
from lib.flipkart import AuthenticationRequired, CheckUnavailable, check
from lib.settings import Store, StorageError, valid_alert_url

ROOT = Path(__file__).resolve().parent
WATCHES = json.loads((ROOT / "data/watches.json").read_text(encoding="utf-8-sig"))
HOME_ESSENTIALS = json.loads((ROOT / "data/home-essentials.json").read_text(encoding="utf-8"))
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


def catalog_row(candidate, offer=None):
    pid, lid, title = candidate.get("productId"), candidate.get("listingId"), candidate.get("title")
    verified_title = offer.get("title") if offer else None
    section, product_type = classification_for(candidate, verified_title)
    legacy_home = section == "home" and not candidate.get("section")
    prefix = "WAT" if section == "watches" else HOME_TYPES.get(product_type) if legacy_home and isinstance(product_type, str) else None
    if (section not in SECTIONS or not valid_catalog_pid(pid, prefix)
            or (legacy_home and not prefix)
            or not isinstance(lid, str) or not re.fullmatch(r"LST" + re.escape(pid) + r"[A-Z0-9]+", lid)
            or not isinstance(title, str) or not title.strip()):
        return None
    brand = next((brand for brand in BRANDS if re.search(r"\b" + re.escape(brand) + r"\b", title, re.I)), None) if section == "watches" else None
    return {
        "id": lid, "productId": pid, "title": title.strip(), "brand": brand or candidate.get("brand"),
        "productType": product_type, "section": section,
        "image": catalog_image(candidate.get("image")),
        "gallery": [image for value in candidate.get("gallery", [])[:8] if (image := catalog_image(value))],
        "specs": candidate.get("specs", {}),
        "url": normal_link(pid, lid),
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
        self.storage_error = None
        self.link_task = None
        self.single_conversion = asyncio.Lock()
        self.link_report = {}
        self.links = {}
        self.link_versions = {}
        self.link_revision = None
        self.last_link_started = None
        self.provider_checks = {}
        self.stop_conversion = False
        self.imported_products = []
        self.catalog_storage_error = None

    def watches(self):
        return [*WATCHES, *(item for item in self.imported_products if section_for(item) == "watches")]

    def candidates(self):
        return [*WATCHES, *self.imported_products, *HOME_ESSENTIALS]

    async def import_products(self, candidates):
        async with self.lock:
            if self.catalog_storage_error:
                raise StorageError("Restore catalog storage before importing products.")
            known = {item["listingId"] for item in self.candidates()}
            added, duplicates = [], []
            for line, candidate in candidates:
                lid = candidate["listingId"]
                if lid in known:
                    duplicates.append(line)
                    continue
                known.add(lid)
                added.append(candidate)
            if len(self.watches()) + sum(section_for(item) == "watches" for item in added) > 1000:
                raise ValueError("The watch catalog supports up to 1,000 listings.")
            if added:
                updated = [*self.imported_products, *added]
                await self.store.exchange("catalog", {"items": updated})
                self.imported_products = updated
            return added, duplicates

    def accounts(self):
        if "accounts" in self.settings:
            return load_accounts({"FK_ACCOUNTS": json.dumps(self.settings["accounts"])})
        return load_accounts()

    def interval(self):
        return self.settings.get("intervalMinutes", self.settings.get("intervalHours", 1) * 60) * 60

    def conversion_interval(self):
        return self.settings.get("conversionMinutes", 60) * 60

    async def restore(self):
        if not self.store.available:
            return
        try:
            catalog = await self.store.exchange("catalog") or {}
            known = {item["listingId"] for item in [*WATCHES, *HOME_ESSENTIALS]}
            for item in catalog.get("items", []):
                if isinstance(item, dict) and catalog_row(item) and item["listingId"] not in known:
                    self.imported_products.append(item)
                    known.add(item["listingId"])
        except (StorageError, TypeError, AttributeError):
            self.catalog_storage_error = "Imported catalog unavailable."
            logger.warning("Could not restore imported watches")
        try:
            self.settings = await self.store.exchange("settings") or {}
        except StorageError as exc:
            self.storage_error = str(exc)
            logger.warning("Watch settings unavailable: %s", exc)
            return
        try:
            snapshot = await self.store.exchange("snapshot") or {}
            self.items = snapshot.get("items", [])
            self.report = snapshot.get("report", {})
            self.last_started = snapshot.get("lastStarted")
            self.updated_at = snapshot.get("updatedAt")
        except StorageError:
            logger.warning("Could not restore watch offer snapshot")
        revision = self.settings.get("affiliateRevision")
        try:
            stored = await self.store.exchange("links") or {}
            self.links = {lid: url for lid, url in stored.get("links", {}).items() if valid_short_link(url)}
            self.link_versions = stored.get("versions", {lid: stored.get("revision") for lid in self.links})
            self.link_report = stored.get("report", {})
            self.last_link_started = stored.get("lastStarted")
            self.provider_checks = stored.get("providerChecks", {})
        except StorageError:
            logger.warning("Could not restore affiliate links")
        self.link_revision = revision
        if self.settings.get("providers"):
            for item in self.items:
                if item.get("affiliateRevision") == revision and valid_short_link(item.get("affiliateUrl")):
                    self.links.setdefault(item["id"], item["affiliateUrl"])
                    self.link_versions.setdefault(item["id"], revision)

    def check_issue(self):
        if self.storage_error:
            return self.storage_error
        try:
            return None if self.accounts() else "Add a signed-in Flipkart account in Accounts."
        except AccountSettingsError:
            return "A Flipkart account setting is invalid. Replace it with a fresh signed-in request."

    def configured(self):
        return self.check_issue() is None

    async def start(self, *, manual=False):
        async with self.lock:
            if self.task and not self.task.done():
                return "running"
            if not manual and self.settings.get("paused"):
                return "paused"
            if not manual and self.last_started is not None and time.time() - self.last_started < self.interval():
                return "already_checked_this_hour" if self.interval() == 3600 else "waiting_for_schedule"
            self.last_started = time.time()
            self.progress = {}
            self.task = asyncio.create_task(self.scan())
            return "started"

    async def scan(self):
        started = time.monotonic()
        offers = []
        next_index = 0
        stop = asyncio.Event()
        settings = self.settings
        candidates = self.candidates()
        sections = {
            name: {"total": 0, "checked": 0, "errors": 0, "eligible": 0} for name in ("watches", "home")
        }
        for candidate in candidates:
            sections.setdefault(section_for(candidate), {"total": 0, "checked": 0, "errors": 0, "eligible": 0})["total"] += 1
        pincode = settings.get("pincode", os.getenv("CHECK_PINCODE", "110001"))

        def scan_stats():
            elapsed = time.monotonic() - started
            checked = sum(section["checked"] for section in sections.values())
            return {"checked": checked, "errors": sum(section["errors"] for section in sections.values()),
                    "eligible": len(offers), "total": len(candidates), "seconds": round(elapsed, 1),
                    "checksPerMinute": round(checked * 60 / elapsed, 1) if elapsed > 0 and checked else 0,
                    "sections": {name: counts.copy() for name, counts in sections.items()}}

        self.progress = scan_stats()

        async def worker(pool):
            nonlocal next_index
            while next_index < len(candidates) and not stop.is_set():
                candidate = candidates[next_index]
                next_index += 1
                section = sections[section_for(candidate)]
                try:
                    item = await pool.check(candidate, pincode)
                    section["checked"] += 1
                    if item:
                        item["image"] = item["image"] or candidate.get("image")
                        item["brand"] = candidate.get("brand")
                        offers.append(item)
                        section["eligible"] += 1
                except AuthenticationRequired:
                    section["errors"] += 1
                    stop.set()
                except CheckUnavailable:
                    section["errors"] += 1
                    # Rejections should end the pass before further load accumulates.
                    if sum(section["errors"] for section in sections.values()) >= 5:
                        stop.set()
                self.progress = scan_stats()

        status = "complete"
        try:
            async with AccountPool(self.accounts(), verifier=check, client_factory=httpx.AsyncClient) as pool:
                async with asyncio.timeout(max(780, len(candidates) * 2)):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(worker(pool))
                        group.create_task(worker(pool))
            if stop.is_set() or self.progress["errors"]:
                status = "partial"
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            # Credentials and response bodies never enter the log or public response.
            logger.warning("Watch refresh stopped (%s)", type(exc).__name__)
            status = "failed"
        finally:
            self.report = {**scan_stats(), "status": status, "finishedAt": datetime.now(timezone.utc).isoformat()}
        completed = self.report["checked"]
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
        if completed and self.settings.get("providers") and self.store.available:
            self.start_links(scheduled=True)

    def current_links(self):
        if self.settings.get("providers"):
            return self.links
        return {}

    def start_links(self, *, force=False, scheduled=False, primary_only=False):
        if self.storage_error or not self.store.available or not self.settings.get("providers"):
            return "not_configured"
        if self.single_conversion.locked() or (self.link_task and not self.link_task.done()):
            return "running"
        if scheduled and not self.settings.get("conversionEnabled", True):
            return "paused"
        revision = self.settings.get("affiliateRevision")
        if (scheduled and self.link_revision == revision and self.last_link_started is not None
                and time.time() < self.last_link_started + self.conversion_interval()):
            return "waiting_for_schedule"
        candidates = [row for candidate in self.candidates() if (row := catalog_row(candidate))
                      and (force or row["id"] not in self.links or self.link_versions.get(row["id"]) != revision)]
        if not candidates:
            return "already_converted"
        self.link_revision = revision
        self.last_link_started = time.time()
        self.stop_conversion = False
        providers = self.settings["providers"]
        if primary_only:
            name = next(iter(providers))
            providers = {name: providers[name]}
        self.link_task = asyncio.create_task(self.convert_links(candidates, revision, providers, force))
        return "started"

    async def save_links(self, revision):
        await self.store.exchange("links", {"revision": revision, "links": self.links, "versions": self.link_versions,
                                          "report": self.link_report, "lastStarted": self.last_link_started,
                                          "providerChecks": self.provider_checks})

    def provider_status(self, name, *, result=None, issue=None):
        status = {"revision": self.settings.get("affiliateRevision"), "at": datetime.now(timezone.utc).isoformat(),
                  "state": "verified" if result else "failed"}
        if result:
            status["message"] = "The provider returned an affiliate link for the exact seller listing."
            status["sample"] = result
        else:
            status.update(code=issue.code, message=str(issue))
        self.provider_checks[name] = status
        return status

    async def test_converter(self, name):
        if self.single_conversion.locked() or (self.link_task and not self.link_task.done()):
            raise ValueError("Stop the current conversion or wait for it to finish before testing.")
        async with self.single_conversion:
            revision = self.settings.get("affiliateRevision")
            token = self.settings.get("providers", {}).get(name)
            if not token:
                raise ValueError("Save this provider’s credential first.")
            fresh = {item["id"] for item in self.items}
            sample = next((item for item in self.watches() if item["listingId"] in fresh), WATCHES[0])
            pid, lid = sample["productId"], sample["listingId"]
            result, issue = None, None
            try:
                async with (asyncio.timeout(18), httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client):
                    result = await convert(client, name, token, normal_link(pid, lid), pid, lid)
                if not result:
                    issue = ConversionError("no_link", "The provider answered without a verified affiliate link.")
            except ConversionError as exc:
                issue = exc
            except (httpx.HTTPError, TimeoutError):
                issue = ConversionError("unreachable", "The provider or its redirect could not be reached. Try again.")
            if revision != self.settings.get("affiliateRevision"):
                raise ValueError("The credential changed during the test. Test the saved credential again.")
            status = self.provider_status(name, result=result, issue=issue)
            await self.save_links(revision)
            return status

    async def replace_link(self, source):
        if self.single_conversion.locked() or (self.link_task and not self.link_task.done()):
            raise ValueError("Wait for the current conversion to finish.")
        async with self.single_conversion:
            revision = self.settings.get("affiliateRevision")
            async with (asyncio.timeout(25), httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client):
                identity = await resolve_product(client, source)
                if not identity:
                    raise ValueError("Enter a Flipkart product URL or supported affiliate link for an exact seller listing.")
                pid, lid, _ = identity
                if not any(row["listingId"] == lid for row in self.candidates()):
                    raise ValueError("That exact seller listing is outside the Dialfolio catalog.")
                clean = normal_link(pid, lid)
                issue = None
                for provider, token in self.settings.get("providers", {}).items():
                    try:
                        link = await convert(client, provider, token, clean, pid, lid)
                    except ConversionError as exc:
                        issue = exc
                        continue
                    except (httpx.HTTPError, ValueError, AttributeError):
                        continue
                    if not link:
                        continue
                    async with self.lock:
                        if revision != self.settings.get("affiliateRevision"):
                            raise ValueError("Converter settings changed. Try the link again.")
                        links = {**self.links, lid: link}
                        versions = {**self.link_versions, lid: revision}
                        await self.store.exchange("links", {"revision": revision, "links": links, "versions": versions,
                                                  "report": self.link_report, "lastStarted": self.last_link_started,
                                                  "providerChecks": self.provider_checks})
                        self.links, self.link_versions = links, versions
                    return {"source": clean, "url": link, "provider": provider}
                raise issue or ValueError("The active converters did not return a verified link for that seller listing.")

    async def convert_links(self, candidates, revision, providers, force):
        self.link_report = {"status": "running", "mode": "replace_all" if force else "fill_pending",
                            "total": len(candidates), "checked": 0, "replaced": 0, "failed": 0, "unavailable": [],
                            "startedAt": datetime.now(timezone.utc).isoformat()}
        unavailable = self.link_report["unavailable"]
        failures = {provider: 0 for provider in providers}
        successful = set()
        next_request = time.monotonic()
        try:
            async with (asyncio.timeout(800),
                        httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False) as client):
                for row in candidates:
                    if self.stop_conversion:
                        break
                    if revision != self.settings.get("affiliateRevision") or not self.settings.get("providers"):
                        self.link_report["status"] = "settings_changed"
                        return
                    if len(unavailable) == len(providers):
                        break
                    for provider, token in providers.items():
                        if provider in unavailable:
                            continue
                        await asyncio.sleep(max(0, next_request - time.monotonic()))
                        next_request = time.monotonic() + 1.05
                        try:
                            link = await convert(client, provider, token, row["url"], row["productId"], row["id"])
                            if revision != self.settings.get("affiliateRevision"):
                                self.link_report["status"] = "settings_changed"
                                return
                            if link:
                                self.links[row["id"]] = link
                                self.link_versions[row["id"]] = revision
                                self.link_report["replaced"] += 1
                                if provider not in successful:
                                    self.provider_status(provider, result=link)
                                    successful.add(provider)
                                failures[provider] = 0
                                break
                            issue = ConversionError("no_link", "The provider answered without a verified affiliate link.")
                        except ConversionError as exc:
                            issue = exc
                        except httpx.HTTPStatusError as exc:
                            issue = http_issue(exc.response.status_code)
                        except (httpx.HTTPError, ValueError, AttributeError):
                            issue = ConversionError("unreachable", "The provider or its redirect could not be reached.")
                        failures[provider] += 1
                        self.link_report.setdefault("providerIssues", {})[provider] = str(issue)
                        if provider not in successful or issue.code in ("auth", "limited"):
                            self.provider_status(provider, issue=issue)
                        if failures[provider] >= 3 or issue.code in ("auth", "limited"):
                            unavailable.append(provider)
                    else:
                        self.link_report["failed"] += 1
                    self.link_report["checked"] += 1
                    if self.link_report["checked"] % 25 == 0:
                        await self.save_links(revision)
            self.link_report["status"] = ("stopped" if self.stop_conversion else
                                          "partial" if unavailable or self.link_report["failed"] else "complete")
        except TimeoutError:
            self.link_report["status"] = "partial"
        except StorageError as exc:
            self.link_report["status"] = "storage_error"
            self.link_report["issue"] = str(exc)
        if revision == self.settings.get("affiliateRevision"):
            self.link_report["finishedAt"] = datetime.now(timezone.utc).isoformat()
            try:
                await self.save_links(revision)
            except StorageError as exc:
                self.link_report["status"] = "storage_error"
                self.link_report["issue"] = str(exc)

    def public(self, *, include_home=False):
        now = datetime.now(timezone.utc)
        offers = {item.get("id"): item for item in self.items}
        links = self.current_links()
        items = []
        candidates = self.candidates() if include_home else self.watches()
        for candidate in candidates:
            offer = offers.get(candidate.get("listingId"))
            values = verified_values(offer, now) if offer else None
            row = catalog_row(candidate, offer if values else None)
            if row is None:
                continue
            if values:
                row.update(values)
                if candidate.get("imported") and isinstance(offer.get("title"), str) and offer["title"].strip():
                    row["title"] = offer["title"]
                    if not row.get("brand"):
                        row["brand"] = catalog_row({**candidate, "title": offer["title"]})["brand"]
                row["image"] = catalog_image(offer.get("image")) or row["image"]
                row["gallery"] = list(dict.fromkeys(row["gallery"] + [
                    image for value in offer.get("gallery", [])[:8] if (image := catalog_image(value))
                ]))
                row["specs"] = {**row["specs"], **offer.get("specs", {})}
            row["directUrl"] = row["url"]
            row["url"] = links.get(row["id"])
            row["affiliate"] = bool(row["url"])
            items.append(row)
        status = "ready" if self.configured() else "not_configured"
        if self.task and not self.task.done():
            status = "refreshing"
        return {"items": items, "updatedAt": self.updated_at, "status": status,
                "showUnverified": self.settings.get("showUnverified") is True,
                "total": len(items), "verifiedCount": sum(item["offerStatus"] == "verified" for item in items)}

    def available_counts(self):
        now = datetime.now(timezone.utc)
        offers = {item.get("id"): item for item in self.items}
        counts = dict.fromkeys(SECTIONS, 0)
        for candidate in self.candidates():
            offer = offers.get(candidate.get("listingId"))
            if offer and verified_values(offer, now) and (row := catalog_row(candidate, offer)):
                counts[row["section"]] += 1
        return counts

    def alert_links(self):
        tg_raw = self.settings["telegramUrl"] if "telegramUrl" in self.settings else os.getenv("ALERT_TELEGRAM_URL", "")
        wa_raw = self.settings["whatsappUrl"] if "whatsappUrl" in self.settings else os.getenv("ALERT_WHATSAPP_URL", "")
        links = {}
        if tg := valid_alert_url(tg_raw, "telegram"):
            links["telegram"] = tg
        if wa := valid_alert_url(wa_raw, "whatsapp"):
            links["whatsapp"] = wa
        return links


collection = Collection()


async def watch_schedule():
    # The external trigger can wake Render. While awake, keep the saved interval
    # even when GitHub delivers the next scheduled event late.
    while True:
        if (not collection.settings.get("paused")
                and (collection.last_started is None or time.time() - collection.last_started >= collection.interval())
                and collection.configured()):
            status = await collection.start()
            if status == "started":
                logger.info("Started due catalog scan from service timer")
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app):
    await collection.restore()
    timer = asyncio.create_task(watch_schedule())
    try:
        yield
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
        tasks = [task for task in (collection.task, collection.link_task) if task and not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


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


STOREFRONT = "https://dialfolio-india.onrender.com"
SHOP_TEMPLATE = (ROOT / "public/index.html").read_text(encoding="utf-8")
SHOP_FIELDS = ("title", "brand", "image", "specs", "price", "mrp", "coins", "pct", "verifiedAt", "offerStatus", "seller", "productType")


@app.get("/")
@app.get("/index.html")
async def storefront():
    snapshot = collection.public(include_home=True)
    cards = []
    home_cards = []
    other_cards = {}
    for row in snapshot["items"]:
        if row["offerStatus"] != "verified" and (row["section"] != "watches" or not snapshot["showUnverified"]):
            continue
        card = {key: row[key] for key in SHOP_FIELDS}
        card["image"] = card["image"] or next(iter(row["gallery"]), None)
        card["url"] = row["url"] or row["directUrl"]
        card["affiliate"] = row["affiliate"]
        if row["section"] == "watches":
            cards.append(card)
        elif row["section"] == "home":
            home_cards.append(card)
        else:
            other_cards.setdefault(row["section"], []).append(card)
    snapshot = {"items": cards, "homeItems": home_cards, "sections": other_cards, "updatedAt": snapshot["updatedAt"],
                "showUnverified": snapshot["showUnverified"], "status": snapshot["status"],
                "alerts": collection.alert_links()}
    data = json.dumps(snapshot, separators=(",", ":")).replace("<", r"\u003c")
    html = SHOP_TEMPLATE.replace("<!--SHOP_DATA-->", '<script type="application/json" id="shop-data">' + data + '</script>')
    return HTMLResponse(html, headers={"Cache-Control": "public, max-age=60",
                                       "Access-Control-Allow-Origin": STOREFRONT})


@app.get("/api/deals")
async def deals(request: Request):
    return denied(request) or JSONResponse(collection.public(), headers=NO_CACHE)


def authorized(request):
    digest = os.getenv("REFRESH_SECRET_SHA256", "")
    if digest:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        return (scheme.lower() == "bearer" and bool(token)
                and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest))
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
    return {"running": bool(collection.task and not collection.task.done()), "lastRun": collection.report,
            "intervalMinutes": collection.interval() // 60}


@app.post("/api/affiliate-refresh")
async def affiliate_refresh(request: Request):
    if not authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return JSONResponse({"status": collection.start_links(scheduled=True)}, status_code=202)


install_admin(app, lambda: collection, ROOT / "admin")
app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="storefront")
