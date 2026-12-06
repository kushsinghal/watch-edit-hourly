import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, PropertyMock, patch

import httpx
from cryptography.fernet import Fernet

import app as server
from lib.admin import updated_settings
from lib.affiliate import ConversionError, convert, normal_link, token_for, verify


class AdminTests(unittest.IsolatedAsyncioTestCase):
    def test_catalog_check_interval_accepts_five_minutes_only_for_scans(self):
        collection = server.Collection()
        settings = {"intervalMinutes": 5, "conversionMinutes": 15, "pincode": "110001",
                    "paused": False, "accounts": [], "providers": {}}
        self.assertEqual(updated_settings(settings, collection)["intervalMinutes"], 5)
        with self.assertRaisesRegex(ValueError, "catalog check interval"):
            updated_settings({**settings, "intervalMinutes": 4}, collection)
        with self.assertRaisesRegex(ValueError, "conversion interval"):
            updated_settings({**settings, "conversionMinutes": 5}, collection)

    async def test_catalog_import_is_private_deduplicates_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": Fernet.generate_key().decode(),
            "WATCH_ADMIN_ID": "admin", "WATCH_ADMIN_PASSWORD": "fixture-admin-password",
        }):
            first = server.Collection()
            pid, lid = "WAT1234567890123", "LSTWAT1234567890123A"
            url = normal_link(pid, lid)
            body = {"links": f"{url}\n{url}&affid=old\nhttps://example.com/watch"}
            auth = {"Authorization": "Basic " + base64.b64encode(b"admin:fixture-admin-password").decode()}
            headers = {**auth, "X-Watch-Admin": "control-room"}
            path = "/api/admin/catalog-import"
            with patch.object(server, "collection", first):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
                    self.assertEqual((await client.post(path, json=body)).status_code, 401)
                    self.assertEqual((await client.post(path, json=body, headers=auth)).status_code, 403)
                    result = await client.post(path, json=body, headers=headers)
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()["added"], 1)
                    self.assertEqual(result.json()["duplicates"], [2])
                    self.assertEqual(result.json()["rejected"][0]["line"], 3)
                    self.assertNotIn(pid, (await client.get("/")).text)
                    self.assertEqual((await client.post(path, json={"links": url}, headers=headers)).json()["added"], 0)
                    self.assertEqual((await client.get("/api/admin/settings", headers=auth)).json()["total"],
                                     len(first.candidates()))
            restored = server.Collection()
            await restored.restore()
            self.assertEqual(restored.watches()[-1]["listingId"], lid)

    async def test_render_generated_standard_base64_key(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": base64.b64encode(b"\xff" * 32).decode(),
        }):
            store = server.Store()
            await store.exchange("settings", {"paused": True})
            self.assertEqual(await store.exchange("settings"), {"paused": True})

    async def test_dealloot_import_filters_priority_and_persists_categorized_exact_listings(self):
        pid = "CBK1234567890123"
        lid = "LST" + pid + "A"
        rows = [
            {"productId": pid, "trackedListingId": lid, "priority": False, "title": "Body Wash Combo"},
            {"productId": "CBK1234567890124", "listingId": "LSTCBK1234567890124A", "priority": True,
             "title": "Priority Shampoo"},
            {"productId": "CBK1234567890125", "priority": False, "title": "Shampoo without a listing"},
        ]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": Fernet.generate_key().decode(),
            "WATCH_ADMIN_ID": "admin", "WATCH_ADMIN_PASSWORD": "fixture-admin-password",
        }):
            collection = server.Collection()
            endpoint = "/api/admin/dealloot-import"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
                with patch.object(server, "collection", collection):
                    self.assertEqual((await client.post(endpoint)).status_code, 401)
                    mock_client = AsyncMock()
                    mock_client.get.return_value = httpx.Response(200, json={"matches": rows}, request=httpx.Request("GET", "https://dealloot.duckdns.org/api/catalogue"))
                    auth = {"X-Watch-Admin": "control-room"}
                    login = {"username": "fixture-user", "password": "fixture-source-password"}
                    with patch("lib.admin.httpx.AsyncClient") as remote:
                        remote.return_value.__aenter__.return_value = mock_client
                        first = await client.post(endpoint, headers=auth, auth=("admin", "fixture-admin-password"), json=login)
                        again = await client.post(endpoint, headers=auth, auth=("admin", "fixture-admin-password"), json=login)
                    self.assertEqual(first.json(), {"added": 1, "duplicates": 0, "priority": 1, "missingDetails": 1,
                                                    "sections": {"personal-care": 1}})
                    self.assertEqual(again.json()["duplicates"], 1)
                    self.assertNotIn(lid, (await client.get("/")).text)
            restored = server.Collection()
            await restored.restore()
            self.assertEqual(restored.imported_products[0]["listingId"], lid)
            self.assertNotIn(login["password"], str(await restored.store.exchange("catalog")))

    async def test_private_settings_survive_restart_and_hide_secrets(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": Fernet.generate_key().decode(),
            "WATCH_ADMIN_PASSWORD": "fixture-admin-password", "FK_COOKIE": "session=original",
        }):
            first = server.Collection()
            with patch.object(server, "collection", first):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
                    self.assertEqual((await client.get("/admin")).status_code, 401)
                    self.assertEqual((await client.get("/admin/control.js")).status_code, 401)
                    self.assertEqual((await client.get("/api/admin/settings")).status_code, 401)
                    auth = {"Authorization": "Basic " + base64.b64encode(b"admin:fixture-admin-password").decode()}
                    self.assertEqual((await client.get("/admin", headers=auth)).status_code, 200)
                    content = {"pincode": "400001", "intervalHours": 2, "paused": True, "showUnverified": True, "accounts": [
                        {"index": 0, "label": "First"},
                        {"label": "Second", "cookie": "curl 'https://www.flipkart.com/' -b 'session=fixture-second'"},
                    ], "providers": {"Sankmo": "fixture-provider-token"}}
                    self.assertEqual((await client.put("/api/admin/settings", headers=auth, json=content)).status_code, 403)
                    response = await client.put("/api/admin/settings", json=content,
                                                headers={**auth, "X-Watch-Admin": "control-room"})
                    self.assertEqual(response.status_code, 200, response.text)
                    public = await client.get("/api/deals", headers=auth)
                    self.assertTrue(public.json()["showUnverified"])
                    for secret in ("fixture-second", "fixture-provider-token", "session=original"):
                        self.assertNotIn(secret, response.text)
                        self.assertNotIn(secret, public.text)
                        self.assertNotIn(secret, (Path(directory) / "settings.enc").read_text())
                    self.assertEqual(await first.start(), "paused")
            restored = server.Collection()
            await restored.restore()
            self.assertEqual(restored.interval(), 7200)
            self.assertEqual(restored.settings["pincode"], "400001")
            self.assertTrue(restored.settings["showUnverified"])
            self.assertEqual([a.cookie for a in restored.accounts()], ["session=original", "session=fixture-second"])

    async def test_render_dashboard_generated_raw_key(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": "k9Vq81Z6L0aYuBy3xPiRsDcJ7tAs2GFo",
        }):
            store = server.Store()
            await store.exchange("settings", {"pincode": "110001"})
            self.assertEqual(await store.exchange("settings"), {"pincode": "110001"})

    async def test_dealloot_api_key_conversion_checks_exact_destination(self):
        pid, lid = "WAT1234567890123", "LSTWAT1234567890123A"
        source = normal_link(pid, lid)
        def reply(request):
            if request.url.host == "dealloot.onrender.com":
                self.assertEqual(request.headers["X-API-Key"], "fixture-api-key")
                self.assertIn(source.encode(), request.content)
                return httpx.Response(200, json={"shortUrl": "https://fkrt.site/owner"})
            self.assertEqual(request.url.host, "fkrt.site")
            return httpx.Response(302, headers={"Location": source + "&affid=owner"})
        self.assertEqual(token_for("Sankmo", "Cookie: id=other; accessToken=fixture-session; safe=yes"), "fixture-session")
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            self.assertEqual(await convert(client, "DealLoot API", "fixture-api-key", source, pid, lid), "https://fkrt.site/owner")

    async def test_replace_all_keeps_existing_links_on_failed_conversion(self):
        collection = server.Collection()
        item = server.WATCHES[0]
        lid = item["listingId"]
        collection.settings = {"providers": {"Sankmo": "fixture-session", "ExtraPe": "fixture-access"}, "affiliateRevision": "new"}
        collection.links[lid] = "https://fkrt.site/old"
        collection.link_versions[lid] = "old"
        with (patch.object(server, "WATCHES", [item]), patch.object(server, "HOME_ESSENTIALS", []),
              patch.object(server.Store, "available", new_callable=PropertyMock, return_value=True),
              patch.object(collection.store, "exchange", new=AsyncMock()),
              patch.object(server, "convert", new=AsyncMock(return_value=None)) as converter):
            self.assertEqual(collection.start_links(force=True, primary_only=True), "started")
            await collection.link_task
            converter.assert_awaited_once()
            self.assertEqual(converter.call_args.args[1:4], ("Sankmo", "fixture-session", normal_link(item["productId"], lid)))
            self.assertEqual(collection.current_links()[lid], "https://fkrt.site/old")
            self.assertEqual(collection.link_report["failed"], 1)
            self.assertEqual(collection.start_links(scheduled=True), "waiting_for_schedule")

    async def test_single_replacement_strips_existing_tracking_before_conversion(self):
        collection = server.Collection()
        item = server.WATCHES[0]
        pid, lid = item["productId"], item["listingId"]
        clean = normal_link(pid, lid)
        collection.settings = {"providers": {"Sankmo": "fixture-session"}, "affiliateRevision": "new"}
        with (patch.object(collection.store, "exchange", new=AsyncMock()) as saved,
              patch.object(server, "convert", new=AsyncMock(return_value="https://fkrt.site/ours")) as converter):
            result = await collection.replace_link(clean + "&affid=old&affExtParam1=old")
            self.assertEqual(result["source"], clean)
            self.assertEqual(converter.call_args.args[3], clean)
            self.assertEqual(collection.current_links()[lid], "https://fkrt.site/ours")
            self.assertEqual(saved.call_args.args[1]["versions"][lid], "new")

    async def test_extrape_reports_body_auth_errors_and_checks_nested_link_candidates(self):
        pid, lid = "WAT1234567890123", "LSTWAT1234567890123A"
        clean = normal_link(pid, lid)
        def answer(request):
            if request.url.host == "www.extrape.com":
                if request.headers["accessToken"] == "expired-fixture":
                    return httpx.Response(200, json={"errorCode": "403", "errorMessage": "Access token expired"})
                return httpx.Response(200, json={"data": {"convertedText": "https://fkrt.co/other https://fkrt.co/match"}})
            destination = clean if request.url.path == "/match" else clean + "X"
            return httpx.Response(302, headers={"Location": destination + "&affid=affiliate"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            with self.assertRaises(ConversionError) as caught:
                await convert(client, "ExtraPe", "expired-fixture", clean, pid, lid)
            self.assertEqual(caught.exception.code, "auth")
            self.assertEqual(await convert(client, "ExtraPe", "valid-fixture", clean, pid, lid), "https://fkrt.co/match")

    async def test_sample_verifies_credential_without_replacing_live_catalog_link(self):
        collection = server.Collection()
        collection.settings = {"providers": {"ExtraPe": "fixture-token"}, "affiliateRevision": "saved-token"}
        with (patch.object(collection.store, "exchange", new=AsyncMock()) as saved,
              patch.object(server, "convert", new=AsyncMock(return_value="https://fkrt.co/sample"))):
            report = await collection.test_converter("ExtraPe")
            self.assertEqual(report["state"], "verified")
            self.assertEqual(collection.current_links(), {})
            self.assertEqual(saved.call_args.args[1]["providerChecks"]["ExtraPe"]["state"], "verified")

    async def test_affiliate_redirect_keeps_exact_listing(self):
        pid, lid = "WAT1234567890123", "LSTWAT1234567890123A"
        def redirect(request):
            listing = lid if request.url.path == "/match" else lid + "B"
            return httpx.Response(302, headers={
                "Location": "https://www.flipkart.com/product/p/itme?pid=" + pid + "&lid=" + listing + "&affid=example",
            })
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            self.assertTrue(await verify(client, "https://fkrt.site/match", pid, lid))
            self.assertFalse(await verify(client, "https://fkrt.site/other", pid, lid))
            self.assertFalse(await verify(client, "https://elsewhere.invalid/match", pid, lid))

    async def test_admin_id_and_storefront_visibility_require_sign_in(self):
        with patch.dict(os.environ, {"WATCH_ADMIN_ID": "watch-owner", "WATCH_ADMIN_USER": "legacy",
                                    "WATCH_ADMIN_PASSWORD": "test-password"}):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="https://test") as client:
                self.assertEqual((await client.get("/api/admin/visibility")).json(), {"visible": False})
                self.assertEqual((await client.get("/admin", auth=("legacy", "test-password"))).status_code, 401)
                allowed = await client.get("/admin", auth=("watch-owner", "test-password"))
                self.assertEqual(allowed.status_code, 200)
                self.assertIn("HttpOnly", allowed.headers["set-cookie"])
                self.assertEqual((await client.get("/api/admin/visibility")).json(), {"visible": True})
                self.assertEqual((await client.get("/api/admin/settings")).status_code, 401)
                with patch.dict(os.environ, {"WATCH_ADMIN_PASSWORD": "new-test-password"}):
                    self.assertEqual((await client.get("/api/admin/visibility")).json(), {"visible": False})
