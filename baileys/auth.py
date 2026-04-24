"""
Authentication state management.
Port of src/Utils/auth-utils.ts and src/Utils/use-multi-file-auth-state.ts
"""

from __future__ import annotations
import asyncio
import base64
import json
import logging
import os
from dataclasses import asdict
from typing import Any

from .crypto.core import (
    KeyPair, Curve, generate_registration_id,
    signed_key_pair, sha256,
)
from .defaults import INITIAL_PREKEY_COUNT

logger = logging.getLogger("baileys.auth")

# ---------------------------------------------------------------------------
# BufferJSON serializer  (port of generics.ts)
# ---------------------------------------------------------------------------

class BufferJSON:
    @staticmethod
    def replacer(key: str, value: Any) -> Any:
        if isinstance(value, (bytes, bytearray)):
            return {"type": "Buffer", "data": base64.b64encode(value).decode()}
        return value

    @staticmethod
    def reviver(key: str, value: Any) -> Any:
        if (
            isinstance(value, dict)
            and value.get("type") == "Buffer"
            and isinstance(value.get("data"), str)
        ):
            return base64.b64decode(value["data"])
        return value

    @classmethod
    def dumps(cls, obj: Any) -> str:
        return json.dumps(obj, default=lambda v: cls.replacer("", v))

    @classmethod
    def loads(cls, s: str) -> Any:
        return json.loads(s, object_hook=lambda d: {
            k: cls.reviver(k, v) for k, v in d.items()
        })


# ---------------------------------------------------------------------------
# initAuthCreds
# ---------------------------------------------------------------------------

def init_auth_creds() -> dict:
    """
    Generate initial authentication credentials.
    Port of initAuthCreds() from auth-utils.ts
    """
    identity_key = Curve.generate_key_pair()
    noise_key = Curve.generate_key_pair()
    pairing_ephemeral_key_pair = Curve.generate_key_pair()
    registration_id = generate_registration_id()

    signed_pre_key = signed_key_pair(identity_key, 1)

    adv_secret_key = base64.b64encode(os.urandom(32)).decode()

    return {
        "noiseKey": {"private": noise_key.private, "public": noise_key.public},
        "pairingEphemeralKeyPair": {
            "private": pairing_ephemeral_key_pair.private,
            "public": pairing_ephemeral_key_pair.public,
        },
        "signedIdentityKey": {
            "private": identity_key.private,
            "public": identity_key.public,
        },
        "signedPreKey": {
            "keyPair": {
                "private": signed_pre_key["key_pair"].private,
                "public": signed_pre_key["key_pair"].public,
            },
            "signature": signed_pre_key["signature"],
            "keyId": signed_pre_key["key_id"],
        },
        "registrationId": registration_id,
        "advSecretKey": adv_secret_key,
        "nextPreKeyId": 1,
        "firstUnuploadedPreKeyId": 1,
        "serverHasPreKeys": False,
        "account": None,
        "me": None,
        "signalIdentities": [],
        "myAppStateKeyId": None,
        "firstAppStateSyncWindowMs": None,
        "accountSyncCounter": 0,
        "accountSettings": {"unarchiveChats": False},
        "deviceId": base64.b64encode(os.urandom(16)).decode(),
        "phoneId": _uuid4_str(),
        "identityId": os.urandom(20),
        "registered": False,
        "backupToken": os.urandom(20),
        "registration": {},
        "pairingCode": None,
        "lastPropHash": None,
        "routingInfo": None,
    }


def _uuid4_str() -> str:
    import uuid
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# In-memory Signal key store
# ---------------------------------------------------------------------------

class InMemorySignalKeyStore:
    """
    Simple in-memory Signal Protocol key store.
    Port of makeInMemorySignalKeyStore() / the keys object in auth state.
    """

    def __init__(self):
        self._store: dict[str, dict[str, Any]] = {}

    async def get(self, key_type: str, ids: list[str]) -> dict[str, Any]:
        result = {}
        store = self._store.get(key_type, {})
        for id_ in ids:
            if id_ in store:
                result[id_] = store[id_]
        return result

    async def set(self, data: dict[str, dict[str, Any]]):
        for key_type, keys in data.items():
            if key_type not in self._store:
                self._store[key_type] = {}
            for id_, value in keys.items():
                if value is None:
                    self._store[key_type].pop(id_, None)
                else:
                    self._store[key_type][id_] = value

    async def clear(self):
        self._store.clear()


# ---------------------------------------------------------------------------
# useMultiFileAuthState
# ---------------------------------------------------------------------------

async def use_multi_file_auth_state(folder: str) -> tuple[dict, Any]:
    """
    Multi-file auth state persisting credentials to disk.
    Port of useMultiFileAuthState() from use-multi-file-auth-state.ts

    Returns:
        (state, save_creds) where:
          state = {"creds": dict, "keys": SignalKeyStore}
          save_creds = async callable to persist creds
    """
    os.makedirs(folder, exist_ok=True)
    creds_file = os.path.join(folder, "creds.json")

    # Load or init credentials
    if os.path.exists(creds_file):
        try:
            with open(creds_file, "r") as f:
                creds = BufferJSON.loads(f.read())
            logger.info("Loaded existing auth credentials from %s", folder)
        except Exception:
            logger.warning("Could not load creds, generating new ones")
            creds = init_auth_creds()
    else:
        creds = init_auth_creds()
        logger.info("Generated new auth credentials")

    # File-backed Signal key store
    keys_store = _FileSignalKeyStore(folder)

    async def save_creds():
        with open(creds_file, "w") as f:
            f.write(BufferJSON.dumps(creds))

    state = {"creds": creds, "keys": keys_store}
    return state, save_creds


class _FileSignalKeyStore:
    """File-backed Signal Protocol key store."""

    def __init__(self, folder: str):
        self._folder = folder

    def _key_file(self, key_type: str) -> str:
        safe = key_type.replace("/", "_").replace(":", "_")
        return os.path.join(self._folder, f"{safe}.json")

    async def get(self, key_type: str, ids: list[str]) -> dict[str, Any]:
        path = self._key_file(key_type)
        if not os.path.exists(path):
            return {}
        try:
            with open(path, "r") as f:
                data = BufferJSON.loads(f.read())
            return {id_: data[id_] for id_ in ids if id_ in data}
        except Exception:
            return {}

    async def set(self, data: dict[str, dict[str, Any]]):
        for key_type, keys in data.items():
            path = self._key_file(key_type)
            existing = {}
            if os.path.exists(path):
                try:
                    with open(path, "r") as f:
                        existing = BufferJSON.loads(f.read())
                except Exception:
                    pass
            for id_, value in keys.items():
                if value is None:
                    existing.pop(id_, None)
                else:
                    existing[id_] = value
            with open(path, "w") as f:
                f.write(BufferJSON.dumps(existing))

    async def clear(self):
        import glob
        for path in glob.glob(os.path.join(self._folder, "*.json")):
            if os.path.basename(path) != "creds.json":
                os.remove(path)


# ---------------------------------------------------------------------------
# Cacheable key store wrapper  (port of makeCacheableSignalKeyStore)
# ---------------------------------------------------------------------------

class CacheableSignalKeyStore:
    """
    Wraps a SignalKeyStore with an in-memory TTL cache.
    Port of makeCacheableSignalKeyStore() from auth-utils.ts
    """

    def __init__(self, store: Any, cache_ttl_ms: int = 300_000):
        self._store = store
        self._cache: dict[str, dict[str, tuple[Any, float]]] = {}
        self._ttl = cache_ttl_ms / 1000.0
        self._lock = asyncio.Lock()

    async def get(self, key_type: str, ids: list[str]) -> dict[str, Any]:
        import time
        now = time.monotonic()
        result = {}
        missing = []

        cache = self._cache.get(key_type, {})
        for id_ in ids:
            if id_ in cache:
                val, ts = cache[id_]
                if now - ts < self._ttl:
                    result[id_] = val
                    continue
            missing.append(id_)

        if missing:
            fetched = await self._store.get(key_type, missing)
            if key_type not in self._cache:
                self._cache[key_type] = {}
            for id_, val in fetched.items():
                self._cache[key_type][id_] = (val, now)
                result[id_] = val

        return result

    async def set(self, data: dict[str, dict[str, Any]]):
        import time
        now = time.monotonic()
        for key_type, keys in data.items():
            if key_type not in self._cache:
                self._cache[key_type] = {}
            for id_, value in keys.items():
                if value is None:
                    self._cache[key_type].pop(id_, None)
                else:
                    self._cache[key_type][id_] = (value, now)
        await self._store.set(data)

    async def clear(self):
        self._cache.clear()
        if hasattr(self._store, "clear"):
            await self._store.clear()
