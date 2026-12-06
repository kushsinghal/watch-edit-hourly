"""Private settings and the last public scan snapshot."""

import base64
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet


class StorageError(RuntimeError):
    """Settings storage could not be opened or written."""


ALERT_HOSTS = {
    "telegram": frozenset({"t.me", "telegram.me", "telegram.dog"}),
    "whatsapp": frozenset({"chat.whatsapp.com", "whatsapp.com", "wa.me"}),
}


def valid_alert_url(value, kind):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    hosts = ALERT_HOSTS.get(kind, frozenset())
    host = (parsed.hostname or "").lower()
    if (parsed.scheme == "https" and host in hosts
            and parsed.username is None and parsed.password is None and parsed.port is None
            and parsed.path not in ("", "/")):
        return text
    return None


class Store:
    def __init__(self):
        self.path = os.getenv("WATCH_LOCAL_STATE_DIR")
        self.url = self.setting("WATCH_REDIS_URL", "UPSTASH_REDIS_REST_URL").rstrip("/")
        self.token = self.setting("WATCH_REDIS_TOKEN", "UPSTASH_REDIS_REST_TOKEN")
        self.key = os.getenv("WATCH_SETTINGS_KEY")

    @staticmethod
    def setting(name, upstash_name):
        value = os.getenv(name, "").strip()
        for line in value.splitlines():
            key, _, content = line.partition("=")
            if key.strip() == upstash_name:
                return content.strip().strip("\"'")
        return value.strip("\"'")

    @property
    def available(self):
        return bool(self.key and (self.path or (self.url and self.token)))

    async def exchange(self, name, value=None):
        if not self.available:
            raise StorageError("Configure persistent settings storage in Render")
        try:
            raw_key = self.key.strip().strip("\"'")
            if re.fullmatch(r"[!-~]{32}", raw_key):
                # Render's dashboard Generate action can return 32 literal characters.
                key = raw_key.encode("ascii")
            elif re.fullmatch(r"[0-9a-fA-F]{64}", raw_key):
                key = bytes.fromhex(raw_key)
            else:
                key = base64.b64decode(raw_key + "=" * (-len(raw_key) % 4), altchars=b"-_", validate=True)
            cipher = Fernet(base64.urlsafe_b64encode(key))
        except ValueError:
            raise StorageError("WATCH_SETTINGS_KEY must be a generated 32-byte key.") from None
        try:
            encoded = cipher.encrypt(json.dumps(value).encode()).decode() if value is not None else None
            if self.path and not os.getenv("RENDER"):
                path = Path(self.path) / (name + ".enc")
                if encoded is None:
                    result = path.read_text() if path.exists() else None
                else:
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(encoded)
                    temporary.replace(path)
                    return
            else:
                endpoint = urlsplit(self.url)
                if (endpoint.scheme != "https" or not (endpoint.hostname or "").endswith(".upstash.io")
                        or endpoint.username or endpoint.password or endpoint.port not in (None, 443)
                        or endpoint.path or endpoint.query or endpoint.fragment or not self.token):
                    raise StorageError("WATCH_REDIS_URL must be the HTTPS Upstash endpoint.")
                key = "watch-edit:" + name
                command = ["GET", key] if encoded is None else ["SET", key, encoded]
                async with httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client:
                    response = await client.post(self.url, json=command, headers={"Authorization": "Bearer " + self.token})
                    if response.status_code in (401, 403):
                        raise StorageError("Upstash rejected WATCH_REDIS_TOKEN. Use the write-capable REST token.")
                    response.raise_for_status()
                    result = response.json()["result"]
                    if encoded is not None:
                        if result != "OK":
                            raise ValueError
                        return
            return json.loads(cipher.decrypt(result.encode())) if result is not None else None
        except StorageError:
            raise
        except httpx.HTTPError:
            raise StorageError("Watch Edit could not reach the Upstash database.") from None
        except Exception:
            raise StorageError("Unable to read or save encrypted Watch Edit data.") from None
