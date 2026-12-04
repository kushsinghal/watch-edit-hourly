"""Independent watch collection. Only the authenticated hourly trigger checks Flipkart."""

import asyncio
import hmac
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from lib.flipkart import AuthenticationRequired, CheckUnavailable, check

ROOT = Path(__file__).resolve().parent
WATCHES = json.loads((ROOT / "data/watches.json").read_text(encoding="utf-8-sig"))
logger = logging.getLogger("watch_edit")


class Collection:
    def __init__(self):
        self.items = []
        self.updated_at = None
        self.last_started = None
        self.task = None
        self.lock = asyncio.Lock()
        self.report = {}

    def configured(self):
        return bool(os.getenv("FK_COOKIE", "").strip() and os.getenv("REFRESH_SECRET", "").strip())

    async def start(self):
        async with self.lock:
            if self.task and not self.task.done():
                return "running"
            if self.last_started is not None and time.monotonic() - self.last_started < 3600:
                return "already_checked_this_hour"
            self.last_started = time.monotonic()
            self.task = asyncio.create_task(self.scan())
            return "started"

    async def scan(self):
        started = time.monotonic()
        offers, errors = [], 0
        completed = 0
        next_index = 0
        stop = asyncio.Event()
        request_lock = asyncio.Lock()
        next_request = 0.0

        async def worker(client):
            nonlocal next_index, next_request, completed, errors
            while next_index < len(WATCHES) and not stop.is_set():
                candidate = WATCHES[next_index]
                next_index += 1
                async with request_lock:
                    await asyncio.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 1
                if stop.is_set():
                    return
                try:
                    item = await check(client, candidate, os.getenv("CHECK_PINCODE", "110001"))
                    completed += 1
                    if item:
                        item["image"] = item["image"] or candidate.get("image")
                        item["brand"] = candidate.get("brand")
                        offers.append(item)
                except AuthenticationRequired:
                    errors += 1
                    stop.set()
                except CheckUnavailable:
                    errors += 1
                    # Rejections should end the pass before further load accumulates.
                    if errors >= 5:
                        stop.set()

        status = "complete"
        try:
            async with httpx.AsyncClient(
                headers={"Cookie": os.environ["FK_COOKIE"]}, timeout=12,
                follow_redirects=False, proxy=os.getenv("FK_PROXY") or None,
                limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            ) as client:
                async with asyncio.timeout(780):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(worker(client))
                        group.create_task(worker(client))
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
                           "eligible": len(offers), "seconds": round(time.monotonic() - started, 1)}
        # Publish one complete snapshot. Failed or unchecked offers disappear from the collection.
        self.items = sorted(offers, key=lambda item: (-item["pct"], item["price"], item["id"]))
        self.updated_at = datetime.now(timezone.utc).isoformat() if completed else None
        logger.info("Watch refresh %s", json.dumps(self.report))

    def public(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=75)).isoformat()
        items = [item for item in self.items if item["verifiedAt"] >= cutoff]
        status = "ready" if self.configured() else "not_configured"
        if self.task and not self.task.done():
            status = "refreshing"
        return {"items": items, "updatedAt": self.updated_at, "status": status}


collection = Collection()


@asynccontextmanager
async def lifespan(app):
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
        return JSONResponse({"error": "Dedicated Flipkart session is required"}, status_code=503)
    return JSONResponse({"status": await collection.start()}, status_code=202)


@app.get("/api/refresh")
async def refresh_status(request: Request):
    if not authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return {"running": bool(collection.task and not collection.task.done()), "lastRun": collection.report}


app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="storefront")
