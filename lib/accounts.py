"""Dedicated account settings and paced verification for the hourly collection."""

import asyncio
import json
import os
import re
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from lib.flipkart import AuthenticationRequired, CheckUnavailable, check
from lib.cookie_input import CookieInputError, cookie_from_input


class AccountSettingsError(ValueError):
    """The private account settings need correction."""


@dataclass(frozen=True)
class Account:
    label: str
    cookie: str = field(repr=False)
    proxy: str | None = field(default=None, repr=False)


def load_accounts(environ=None):
    """Read JSON, numbered account settings, or the legacy single account."""
    environ = os.environ if environ is None else environ
    raw = environ.get("FK_ACCOUNTS", "").strip()
    if raw:
        try:
            records = json.loads(raw)
        except (ValueError, TypeError):
            raise AccountSettingsError("FK_ACCOUNTS must be a JSON array of account objects") from None
        if not isinstance(records, list):
            raise AccountSettingsError("FK_ACCOUNTS must be a JSON array of account objects")
    else:
        numbered = sorted(
            (int(match.group(1)), key) for key in environ
            if (match := re.fullmatch(r"FK_COOKIE_([0-9]+)", key)) and environ[key].strip()
        )
        records = [
            {"label": f"Account {number}", "cookie": environ[key],
             "proxy": environ.get("FK_PROXY_" + key.removeprefix("FK_COOKIE_")) or environ.get("FK_PROXY")}
            for number, key in numbered
        ]
        if not records:
            cookie = environ.get("FK_COOKIE", "")
            records = [{"cookie": cookie, "proxy": environ.get("FK_PROXY")}] if cookie.strip() else []

    accounts, seen = [], set()
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise AccountSettingsError("Each account must contain a cookie and an optional label or proxy")
        try:
            cookie = cookie_from_input(record.get("cookie"))
        except CookieInputError as exc:
            raise AccountSettingsError(str(exc)) from None
        label = record.get("label", f"Account {index}")
        if not isinstance(label, str) or not label.strip() or "\r" in label or "\n" in label:
            raise AccountSettingsError("Account labels must be nonempty text on a single line")
        proxy = record.get("proxy")
        if proxy:
            if not isinstance(proxy, str) or "\r" in proxy or "\n" in proxy:
                raise AccountSettingsError("Account proxies must be valid HTTP or HTTPS URLs")
            try:
                parsed = urlsplit(proxy)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.port == 0:
                    raise ValueError
            except ValueError:
                raise AccountSettingsError("Account proxies must be valid HTTP or HTTPS URLs") from None
        elif proxy is not None and not isinstance(proxy, str):
            raise AccountSettingsError("Account proxies must be valid HTTP or HTTPS URLs")
        if cookie not in seen:
            seen.add(cookie)
            accounts.append(Account(label.strip(), cookie, proxy or None))
    return tuple(accounts)


@dataclass
class _Entry:
    client: object
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    disabled: bool = False


class AccountPool:
    """Rotate dedicated accounts while limiting each session to one active read."""

    def __init__(self, accounts, verifier=check, client_factory=httpx.AsyncClient):
        self.accounts = accounts
        self.verifier = verifier
        self.client_factory = client_factory
        self.entries = []
        self.stack = AsyncExitStack()
        self.cursor = 0
        self.pace_lock = asyncio.Lock()
        self.next_request = 0.0

    async def __aenter__(self):
        try:
            for account in self.accounts:
                client = self.client_factory(
                    headers={"Cookie": account.cookie}, timeout=12, follow_redirects=False,
                    proxy=account.proxy,
                    limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
                )
                self.entries.append(_Entry(await self.stack.enter_async_context(client)))
        except BaseException:
            await self.stack.aclose()
            raise
        return self

    async def __aexit__(self, *exc):
        return await self.stack.__aexit__(*exc)

    def _choose(self):
        available = []
        for offset in range(len(self.entries)):
            index = (self.cursor + offset) % len(self.entries)
            entry = self.entries[index]
            if not entry.disabled:
                available.append((index, entry))
                if not entry.lock.locked():
                    break
        if not available:
            raise AuthenticationRequired("All dedicated Flipkart sessions need renewal")
        index, entry = available[-1]
        self.cursor = (index + 1) % len(self.entries)
        return entry

    async def check(self, candidate, pincode):
        attempts = 0
        while attempts < len(self.entries):
            entry = self._choose()
            async with entry.lock:
                if entry.disabled:
                    continue
                async with self.pace_lock:
                    await asyncio.sleep(max(0, self.next_request - time.monotonic()))
                    self.next_request = time.monotonic() + 1
                attempts += 1
                try:
                    return await self.verifier(entry.client, candidate, pincode)
                except AuthenticationRequired:
                    entry.disabled = True
        if not any(not entry.disabled for entry in self.entries):
            raise AuthenticationRequired("All dedicated Flipkart sessions need renewal")
        raise CheckUnavailable("Dedicated Flipkart sessions were rejected during this check")
