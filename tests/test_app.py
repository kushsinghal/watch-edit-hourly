import asyncio
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx

import app as server
from lib.flipkart import AuthenticationRequired, CheckUnavailable


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.collection = server.Collection()
        self.patch_collection = patch.object(server, "collection", self.collection)
        self.patch_collection.start()
        self.patch_env = patch.dict(os.environ, {"FK_COOKIE": "dedicated-test-cookie", "REFRESH_SECRET": "test-refresh-secret"})
        self.patch_env.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")

    async def asyncTearDown(self):
        if self.collection.task and not self.collection.task.done():
            self.collection.task.cancel()
            try:
                await self.collection.task
            except asyncio.CancelledError:
                pass
        await self.client.aclose()
        self.patch_env.stop()
        self.patch_collection.stop()

    async def test_public_reads_never_start_a_scan(self):
        with patch.object(self.collection, "start", new=AsyncMock(side_effect=AssertionError("A public read started a scan"))):
            replies = await asyncio.gather(*(self.client.get("/api/deals") for _ in range(5)))
            health = await self.client.get("/api/health")
        self.assertTrue(all(reply.status_code == 200 for reply in replies))
        self.assertEqual(health.status_code, 200)
        self.assertIsNone(self.collection.task)

    async def test_refresh_requires_the_configured_secret(self):
        with patch.object(self.collection, "start", new=AsyncMock()) as start:
            missing = await self.client.post("/api/refresh")
            wrong = await self.client.post("/api/refresh", headers={"Authorization": "Bearer wrong"})
            status = await self.client.get("/api/refresh")
            self.assertEqual([missing.status_code, wrong.status_code, status.status_code], [401, 401, 401])
            start.assert_not_awaited()

    async def test_overlapping_authenticated_triggers_run_once_per_hour(self):
        gate = asyncio.Event()
        calls = 0

        async def scan():
            nonlocal calls
            calls += 1
            await gate.wait()

        headers = {"Authorization": "Bearer test-refresh-secret"}
        with patch.object(self.collection, "scan", new=scan):
            replies = await asyncio.gather(*(self.client.post("/api/refresh", headers=headers) for _ in range(8)))
            statuses = [reply.json()["status"] for reply in replies]
            self.assertEqual(statuses.count("started"), 1)
            self.assertEqual(statuses.count("running"), 7)
            self.assertEqual(calls, 1)
            gate.set()
            await self.collection.task
            reply = await self.client.post("/api/refresh", headers=headers)
            self.assertEqual(reply.json()["status"], "already_checked_this_hour")
            self.collection.last_started -= 3601
            reply = await self.client.post("/api/refresh", headers=headers)
            self.assertEqual(reply.json()["status"], "started")
            await self.collection.task
            self.assertEqual(calls, 2)

    async def test_old_cached_offers_expire_without_rechecking(self):
        now = datetime.now(timezone.utc)
        self.collection.items = [
            {"id": "fresh", "verifiedAt": (now - timedelta(minutes=74)).isoformat()},
            {"id": "stale", "verifiedAt": (now - timedelta(minutes=76)).isoformat()},
        ]
        reply = await self.client.get("/api/deals")
        self.assertEqual([item["id"] for item in reply.json()["items"]], ["fresh"])
        self.assertIsNone(self.collection.task)

    async def test_missing_session_cannot_start_scan(self):
        with patch.dict(os.environ, {"FK_COOKIE": ""}):
            reply = await self.client.post("/api/refresh", headers={"Authorization": "Bearer test-refresh-secret"})
        self.assertEqual(reply.status_code, 503)
        self.assertIsNone(self.collection.task)

    async def test_nonqualifying_and_failed_reads_do_not_publish_old_or_unverified_offers(self):
        self.collection.items = [{"id": "old"}]
        candidates = [{"productId": "first"}, {"productId": "second"}]
        with patch.object(server, "WATCHES", candidates), patch.object(server, "check", new=AsyncMock(side_effect=[None, CheckUnavailable("unavailable")])), patch.object(server.asyncio, "sleep", new=AsyncMock()):
            await self.collection.scan()
        self.assertEqual(self.collection.items, [])
        self.assertEqual(self.collection.report["status"], "partial")
        self.assertEqual(self.collection.report["errors"], 1)
        self.assertEqual(self.collection.report["eligible"], 0)


if __name__ == "__main__":
    unittest.main()
