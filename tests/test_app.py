import asyncio
import hashlib
import json
import os
import re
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
        self.patch_env = patch.dict(os.environ, {"FK_COOKIE": "session=dedicated-test-cookie", "REFRESH_SECRET": "test-refresh-secret", "WATCH_ADMIN_ID": "admin", "WATCH_ADMIN_PASSWORD": "test-password"})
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
            replies = await asyncio.gather(*(self.client.get("/") for _ in range(5)))
            health = await self.client.get("/api/health")
        self.assertTrue(all(reply.status_code == 200 for reply in replies))
        self.assertEqual(health.status_code, 200)
        self.assertIsNone(self.collection.task)

    async def test_private_catalog_and_public_html(self):
        response = await self.client.get("/api/deals")
        self.assertEqual(response.status_code, 401)
        guest = await self.client.get("/")
        self.assertIn('"items":[]', guest.text)
        self.assertNotIn(server.WATCHES[0]["listingId"], guest.text)
        self.assertEqual(guest.headers["access-control-allow-origin"], server.STOREFRONT)
        self.collection.settings["showUnverified"] = True
        guest = await self.client.get("/")
        self.assertIn(server.WATCHES[0]["listingId"], guest.text)
        self.assertNotIn('"productId":', guest.text)

    async def test_refresh_requires_the_configured_secret(self):
        with patch.object(self.collection, "start", new=AsyncMock()) as start:
            missing = await self.client.post("/api/refresh")
            wrong = await self.client.post("/api/refresh", headers={"Authorization": "Bearer wrong"})
            status = await self.client.get("/api/refresh")
            affiliate = await self.client.post("/api/affiliate-refresh")
            self.assertEqual([missing.status_code, wrong.status_code, status.status_code, affiliate.status_code], [401] * 4)
            start.assert_not_awaited()

    async def test_home_essentials_publish_only_fresh_offers_in_their_own_section(self):
        watch = server.WATCHES[0]
        home, unchecked = server.HOME_ESSENTIALS[:2]
        self.collection.settings['showUnverified'] = True
        self.collection.items = [{
            'id': home['listingId'], 'price': 299, 'coins': 297, 'seller': 'Sample seller',
            'verifiedAt': datetime.now(timezone.utc).isoformat(),
        }]
        with patch.object(server, 'WATCHES', [watch]), patch.object(server, 'HOME_ESSENTIALS', [home, unchecked]):
            response = await self.client.get('/?section=home')
            counts = self.collection.available_counts()
            self.assertEqual((counts['watches'], counts['home']), (0, 1))
        payload = json.loads(re.search(r'<script type="application/json" id="shop-data">(.*?)</script>', response.text)[1])
        self.assertEqual([row['title'] for row in payload['items']], [watch['title']])
        self.assertEqual([row['title'] for row in payload['homeItems']], [home['title']])
        card = payload['homeItems'][0]
        self.assertEqual(card['productType'], home['productType'])
        self.assertEqual((card['price'], card['coins'], card['offerStatus']), (299, 297, 'verified'))
        self.assertIn(home['listingId'], card['url'])

    async def test_legacy_other_deals_are_reclassified_in_cached_offer_snapshot(self):
        titles = ["STITCHNEST Velvet 1 Seater Sofa Checkered Cover"] * 2 + [
            "BRILLARE Lavender Love Gift Box", "BRILLARE Saffron Swirl Gift Box", "BRILLARE Minty Fresh Gift Box",
            "Gentle Touch Baby Massage Oil & Lotion Combo", "Gentle Touch Baby Massage Oil",
            "VANVASI AYURVEDA Pure Himalayan Shilajit Gold Resin",
        ]
        for index, title in enumerate(titles):
            pid = f"ABC{index:013d}"
            lid = f"LST{pid}A"
            self.collection.imported_products.append({"productId": pid, "listingId": lid, "title": title,
                                                      "section": "other", "imported": True})
            self.collection.items.append({"id": lid, "title": title, "price": 100, "coins": 95,
                                          "seller": "Sample seller", "verifiedAt": datetime.now(timezone.utc).isoformat()})
        response = await self.client.get('/')
        payload = json.loads(re.search(r'<script type="application/json" id="shop-data">(.*?)</script>', response.text)[1])
        self.assertEqual([row["productType"] for row in payload["homeItems"]], ["sofa cover", "sofa cover"])
        self.assertCountEqual([row["title"] for row in payload["sections"]["personal-care"]], titles[2:])
        self.assertNotIn("other", payload["sections"])
        counts = self.collection.available_counts()
        self.assertEqual((counts["home"], counts["personal-care"], counts["other"]), (2, 6, 0))

    async def test_rotated_scheduler_credential(self):
        digest = hashlib.sha256(b"new-scheduler-secret").hexdigest()
        with patch.dict(os.environ, {"REFRESH_SECRET_SHA256": digest}):
            for token in ("test-refresh-secret", digest):
                response = await self.client.get("/api/refresh", headers={"Authorization": "Bearer " + token})
                self.assertEqual(response.status_code, 401)
            response = await self.client.get("/api/refresh", headers={"Authorization": "Bearer new-scheduler-secret"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["intervalMinutes"], 60)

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

    async def test_awake_timer_starts_only_due_configured_unpaused_scans(self):
        with patch.object(self.collection, "start", new_callable=AsyncMock) as start:
            async def tick():
                with patch.object(asyncio, "sleep", side_effect=asyncio.CancelledError):
                    with self.assertRaises(asyncio.CancelledError):
                        await server.watch_schedule()

            self.collection.settings["paused"] = True
            await tick()
            self.collection.settings["paused"] = False
            self.collection.last_started = server.time.time()
            await tick()
            self.collection.last_started -= self.collection.interval()
            with patch.object(self.collection, "configured", return_value=False):
                await tick()
            start.assert_not_awaited()
            await tick()
            start.assert_awaited_once_with()

    async def test_old_cached_offers_expire_without_rechecking(self):
        now = datetime.now(timezone.utc)
        fresh, stale = server.WATCHES[:2]
        self.collection.items = [
            {"id": fresh["listingId"], "verifiedAt": (now - timedelta(minutes=74)).isoformat(),
             "price": 1000, "coins": 500, "seller": "RetailNet"},
            {"id": stale["listingId"], "verifiedAt": (now - timedelta(minutes=76)).isoformat(),
             "price": 1000, "coins": 990, "seller": "RetailNet"},
        ]
        reply = await self.client.get("/api/deals", auth=("admin", "test-password"))
        payload = reply.json()
        by_lid = {item["id"]: item for item in payload["items"]}
        self.assertEqual(payload["verifiedCount"], 1)
        self.assertEqual(by_lid[fresh["listingId"]]["pct"], 50)
        self.assertEqual(by_lid[stale["listingId"]]["offerStatus"], "unverified")
        self.assertIsNone(by_lid[stale["listingId"]]["price"])
        self.assertIsNone(self.collection.task)

    async def test_all_imported_watches_are_browsable_before_login(self):
        with patch.dict(os.environ, {"FK_COOKIE": ""}):
            payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        self.assertEqual(payload["status"], "not_configured")
        self.assertFalse(payload["showUnverified"])
        self.assertEqual(payload["total"], len(server.WATCHES))
        self.assertEqual(payload["verifiedCount"], 0)
        self.assertEqual(len({item["id"] for item in payload["items"]}), len(server.WATCHES))
        self.assertTrue(all(item["image"] and item["url"] is None for item in payload["items"]))
        for item in payload["items"]:
            self.assertEqual(item["offerStatus"], "unverified")
            for key in ("price", "coins", "pct", "verifiedAt", "mrp"):
                self.assertIsNone(item[key])
        self.assertIsNone(self.collection.task)

    async def test_verified_overlay_keeps_exact_identity_and_safe_links(self):
        candidate = server.WATCHES[0]
        self.collection.items = [
            {"id": candidate["listingId"], "verifiedAt": datetime.now(timezone.utc).isoformat(),
             "price": 1000, "coins": 500, "pct": 99, "seller": "RetailNet",
             "url": "https://attacker.invalid", "title": "Another product", "image": "https://attacker.invalid/image"},
            {"id": "LSTWATUNKNOWN00000000", "verifiedAt": datetime.now(timezone.utc).isoformat(),
             "price": 1000, "coins": 990, "seller": "Another seller"},
        ]
        payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        row = next(item for item in payload["items"] if item["id"] == candidate["listingId"])
        self.assertEqual(payload["total"], len(server.WATCHES))
        self.assertEqual(payload["verifiedCount"], 1)
        self.assertEqual(row["title"], candidate["title"])
        self.assertEqual(row["pct"], 50)
        self.assertEqual(row["productId"], candidate["productId"])
        self.assertEqual(row["id"], candidate["listingId"])
        self.assertIsNone(row["url"])
        self.assertEqual(row["directUrl"], server.normal_link(candidate["productId"], candidate["listingId"]))
        self.assertNotIn("attacker", row["image"])

    async def test_verified_affiliate_links_are_independent_of_offer_expiry(self):
        lid = server.WATCHES[0]["listingId"]
        self.collection.settings = {"affiliateRevision": "saved", "providers": {"Sankmo": "token"}}
        self.collection.link_revision = "saved"
        self.collection.links = {lid: "https://fkrt.site/owner-link"}
        payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        row = next(item for item in payload["items"] if item["id"] == lid)
        self.assertEqual(row["url"], "https://fkrt.site/owner-link")
        self.assertIsNone(row["price"])
        self.collection.settings["affiliateRevision"] = "changed"
        payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        self.assertEqual(next(item for item in payload["items"] if item["id"] == lid)["url"], "https://fkrt.site/owner-link")

    async def test_catalog_brand_prefers_watch_title_over_incorrect_source_brand(self):
        candidate = {**server.WATCHES[0], "title": "Fossil Analog Watch", "brand": "Titan"}
        with patch.object(server, "WATCHES", [candidate]), patch.object(server, "BRANDS", ["Fossil", "Titan"]):
            payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        row, = payload["items"]
        self.assertEqual(row["brand"], "Fossil")

    async def test_invalid_metadata_and_invalid_offer_values_cannot_publish(self):
        candidate = server.WATCHES[0]
        bad = {**candidate, "productId": "SHT0000000000000"}
        unsafe_image = {**candidate, "image": "https://user:password@img.flixcart.com/test.jpg"}
        with patch.object(server, "WATCHES", [bad, unsafe_image]):
            self.collection.items = [{"id": candidate["listingId"], "verifiedAt": datetime.now(timezone.utc).isoformat(),
                                      "price": True, "coins": float("inf"), "seller": "RetailNet"}]
            payload = (await self.client.get("/api/deals", auth=("admin", "test-password"))).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["verifiedCount"], 0)
        self.assertIsNone(payload["items"][0]["image"])

    async def test_missing_session_cannot_start_scan(self):
        with patch.dict(os.environ, {"FK_COOKIE": ""}):
            reply = await self.client.post("/api/refresh", headers={"Authorization": "Bearer test-refresh-secret"})
        self.assertEqual(reply.status_code, 503)
        self.assertIsNone(self.collection.task)

    async def test_nonqualifying_and_failed_reads_do_not_publish_old_or_unverified_offers(self):
        self.collection.items = [{"id": "old"}]
        with (patch.object(server, "WATCHES", server.WATCHES[:1]),
              patch.object(server, "HOME_ESSENTIALS", server.HOME_ESSENTIALS[:1]),
              patch.object(server, "check", new=AsyncMock(side_effect=[None, CheckUnavailable("unavailable")])),
              patch.object(server.asyncio, "sleep", new=AsyncMock())):
            await self.collection.scan()
        self.assertEqual(self.collection.items, [])
        self.assertEqual(self.collection.report["status"], "partial")
        self.assertEqual(self.collection.report["errors"], 1)
        self.assertEqual(self.collection.report["eligible"], 0)
        self.assertEqual(self.collection.report["sections"], {
            "watches": {"total": 1, "checked": 1, "errors": 0, "eligible": 0},
            "home": {"total": 1, "checked": 0, "errors": 1, "eligible": 0},
        })
        self.assertGreater(self.collection.report["checksPerMinute"], 0)

    async def test_storefront_exposes_seller_and_validated_alerts_only(self):
        candidate = server.WATCHES[0]
        self.collection.items = [
            {"id": candidate["listingId"], "verifiedAt": datetime.now(timezone.utc).isoformat(),
             "price": 2499, "mrp": 4995, "coins": 1250, "seller": "RetailNet"},
        ]
        with patch.dict(os.environ, {
            "ALERT_TELEGRAM_URL": "https://t.me/dialfolio_alerts",
            "ALERT_WHATSAPP_URL": "https://evil.example/phish",
        }):
            guest = await self.client.get("/")
        self.assertIn('"seller":"RetailNet"', guest.text)
        self.assertIn('"telegram":"https://t.me/dialfolio_alerts"', guest.text)
        self.assertNotIn("evil.example", guest.text)
        self.assertNotIn('"productId":', guest.text)

        self.collection.settings["telegramUrl"] = "javascript:alert(1)"
        self.collection.settings["whatsappUrl"] = "https://chat.whatsapp.com/ABC123xyz"
        guest = await self.client.get("/")
        self.assertNotIn("javascript:", guest.text)
        self.assertNotIn("dialfolio_alerts", guest.text)
        self.assertIn('"whatsapp":"https://chat.whatsapp.com/ABC123xyz"', guest.text)


if __name__ == "__main__":
    unittest.main()
