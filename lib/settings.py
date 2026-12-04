"""Private settings and the last public scan snapshot."""

import base64
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet


class StorageError(RuntimeError):
    """Settings storage could not be opened or written."""


class Store:
    def __init__(self):
        self.path = os.getenv("WATCH_LOCAL_STATE_DIR")
        self.url = os.getenv("WATCH_REDIS_URL", "").rstrip("/")
        self.token = os.getenv("WATCH_REDIS_TOKEN")
        self.key = os.getenv("WATCH_SETTINGS_KEY")

    @property
    def available(self):
        return bool(self.key and (self.path or (self.url and self.token)))

    async def exchange(self, name, value=None):
        if not self.available:
            raise StorageError("Configure persistent settings storage in Render")
        try:
            # Render generates standard Base64. Fernet expects URL-safe Base64.
            key = base64.b64decode(self.key.strip(), altchars=b"-_", validate=True)
            cipher = Fernet(base64.urlsafe_b64encode(key))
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
                    raise ValueError
                key = "watch-edit:" + name
                command = ["GET", key] if encoded is None else ["SET", key, encoded]
                async with httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client:
                    response = await client.post(self.url, json=command, headers={"Authorization": "Bearer " + self.token})
                    response.raise_for_status()
                    result = response.json()["result"]
                    if encoded is not None:
                        if result != "OK":
                            raise ValueError
                        return
            return json.loads(cipher.decrypt(result.encode())) if result is not None else None
        except Exception:
            raise StorageError("Unable to read or save private settings storage") from None
