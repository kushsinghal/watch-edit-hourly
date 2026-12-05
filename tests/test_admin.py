import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet

import app as server
from lib.affiliate import verify


class AdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_render_generated_standard_base64_key(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "WATCH_LOCAL_STATE_DIR": directory, "WATCH_SETTINGS_KEY": base64.b64encode(b"\xff" * 32).decode(),
        }):
            store = server.Store()
            await store.exchange("settings", {"paused": True})
            self.assertEqual(await store.exchange("settings"), {"paused": True})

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
                    public = await client.get("/api/deals")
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
