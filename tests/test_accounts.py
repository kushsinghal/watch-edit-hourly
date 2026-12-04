import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from lib.accounts import AccountPool, AccountSettingsError, load_accounts
from lib.flipkart import AuthenticationRequired, CheckUnavailable


class SettingsTests(unittest.TestCase):
    def test_multiple_accounts_override_legacy_and_deduplicate_cookies(self):
        accounts = load_accounts({"FK_ACCOUNTS": json.dumps([
            {"label": "First", "cookie": "session=first"},
            {"label": "Second", "cookie": "session=second", "proxy": "https://proxy.example:8443"},
            {"label": "Duplicate", "cookie": "session=first"},
        ]), "FK_COOKIE": "session=legacy"})
        self.assertEqual(len(accounts), 2)
        self.assertEqual([account.label for account in accounts], ["First", "Second"])
        self.assertNotIn("session=", repr(accounts))

    def test_legacy_account_is_supported(self):
        accounts = load_accounts({"FK_COOKIE": "session=legacy"})
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].cookie, "session=legacy")
        self.assertEqual(load_accounts({}), ())

    def test_numbered_curl_accounts_are_numeric_sorted_and_share_proxy_fallback(self):
        accounts = load_accounts({
            "FK_COOKIE_10": "curl https://www.flipkart.com/ -b 'session=tenth'",
            "FK_COOKIE_2": "session=second",
            "FK_COOKIE_1": "curl https://www.flipkart.com/ -H 'Cookie: session=first'",
            "FK_COOKIE_3": "",
            "FK_COOKIE": "session=legacy",
            "FK_PROXY": "https://shared.example:443",
            "FK_PROXY_2": "http://second.example:8080",
        })
        self.assertEqual([account.cookie for account in accounts], ["session=first", "session=second", "session=tenth"])
        self.assertEqual([account.label for account in accounts], ["Account 1", "Account 2", "Account 10"])
        self.assertEqual(accounts[0].proxy, "https://shared.example:443")
        self.assertEqual(accounts[1].proxy, "http://second.example:8080")

    def test_json_precedes_numbered_and_extracted_cookies_are_deduplicated(self):
        accounts = load_accounts({
            "FK_ACCOUNTS": json.dumps([
                {"cookie": "curl https://www.flipkart.com/ -b 'session=first'"},
                {"cookie": "session=first"},
            ]),
            "FK_COOKIE_1": "session=numbered",
            "FK_COOKIE": "session=legacy",
        })
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].cookie, "session=first")

    def test_invalid_private_settings_return_generic_errors(self):
        invalid = [
            '{"cookie":"private-secret"}',
            '[',
            '["private-secret"]',
            '[{"cookie":"private-secret\\r\\nInjected: yes"}]',
            '[{"cookie":"private-secret","proxy":"file:///private-secret"}]',
        ]
        for raw in invalid:
            with self.subTest(raw=raw):
                with self.assertRaises(AccountSettingsError) as context:
                    load_accounts({"FK_ACCOUNTS": raw})
                self.assertNotIn("private-secret", str(context.exception))


class Client:
    def __init__(self, **kwargs):
        self.cookie = kwargs["headers"]["Cookie"]
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def accounts(self):
        return load_accounts({"FK_ACCOUNTS": '[{"cookie":"session=first"},{"cookie":"session=second"}]'})

    async def test_round_robin_uses_both_accounts_and_closes_clients(self):
        used = []

        async def verify(client, candidate, pin):
            used.append(client.cookie)
            return {"id": candidate["id"]}

        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()):
            async with AccountPool(self.accounts(), verifier=verify, client_factory=Client) as pool:
                for index in range(4):
                    await pool.check({"id": index}, "110001")
        self.assertEqual(used, ["session=first", "session=second"] * 2)
        self.assertTrue(all(entry.client.closed for entry in pool.entries))

    async def test_expired_account_is_disabled_and_candidate_uses_one_fallback(self):
        used = []

        async def verify(client, candidate, pin):
            used.append(client.cookie)
            if client.cookie == "session=first":
                raise AuthenticationRequired("expired")
            return {"id": candidate["id"]}

        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()) as paced:
            async with AccountPool(self.accounts(), verifier=verify, client_factory=Client) as pool:
                self.assertEqual(await pool.check({"id": 1}, "110001"), {"id": 1})
                await pool.check({"id": 2}, "110001")
                self.assertTrue(pool.entries[0].disabled)
        self.assertEqual(used, ["session=first", "session=second", "session=second"])
        self.assertEqual(paced.await_count, 3)

    async def test_all_expired_accounts_stop_without_unbounded_retries(self):
        verify = AsyncMock(side_effect=AuthenticationRequired("expired"))
        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()):
            async with AccountPool(self.accounts(), verifier=verify, client_factory=Client) as pool:
                with self.assertRaises(AuthenticationRequired):
                    await pool.check({}, "110001")
                with self.assertRaises(AuthenticationRequired):
                    await pool.check({}, "110001")
        self.assertEqual(verify.await_count, 2)

    async def test_two_expired_accounts_reach_third_valid_account_for_same_candidate(self):
        accounts = load_accounts({"FK_COOKIE_1": "session=first", "FK_COOKIE_2": "session=second", "FK_COOKIE_3": "session=third"})
        used = []

        async def verify(client, candidate, pin):
            used.append(client.cookie)
            if client.cookie != "session=third":
                raise AuthenticationRequired("expired")
            return {"id": candidate["id"]}

        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()) as paced:
            async with AccountPool(accounts, verifier=verify, client_factory=Client) as pool:
                self.assertEqual(await pool.check({"id": 1}, "110001"), {"id": 1})
        self.assertEqual(used, ["session=first", "session=second", "session=third"])
        self.assertEqual(paced.await_count, 3)

    async def test_transient_errors_remain_unknown_without_retrying_same_candidate(self):
        verify = AsyncMock(side_effect=CheckUnavailable("temporary"))
        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()):
            async with AccountPool(self.accounts(), verifier=verify, client_factory=Client) as pool:
                with self.assertRaises(CheckUnavailable):
                    await pool.check({}, "110001")
                self.assertFalse(any(entry.disabled for entry in pool.entries))
        self.assertEqual(verify.await_count, 1)

    async def test_one_account_never_has_two_simultaneous_reads(self):
        active, peak = {}, {}
        entered = asyncio.Event()
        release = asyncio.Event()

        async def verify(client, candidate, pin):
            cookie = client.cookie
            active[cookie] = active.get(cookie, 0) + 1
            peak[cookie] = max(peak.get(cookie, 0), active[cookie])
            if sum(active.values()) == 2:
                entered.set()
            await release.wait()
            active[cookie] -= 1
            return None

        with patch("lib.accounts.asyncio.sleep", new=AsyncMock()):
            async with AccountPool(self.accounts(), verifier=verify, client_factory=Client) as pool:
                tasks = [asyncio.create_task(pool.check({}, "110001")) for _ in range(4)]
                await asyncio.wait_for(entered.wait(), 1)
                release.set()
                await asyncio.gather(*tasks)
        self.assertEqual(peak, {"session=first": 1, "session=second": 1})


if __name__ == "__main__":
    unittest.main()
