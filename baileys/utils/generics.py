"""
Generic utility functions.
Port of src/Utils/generics.ts
"""

from __future__ import annotations
import asyncio
import base64
import hashlib
import os
import time
import uuid
from typing import Any, Callable, TypeVar

T = TypeVar("T")


def delay(ms: int) -> asyncio.Task:
    """Sleep for ms milliseconds (returns awaitable)."""
    return asyncio.sleep(ms / 1000.0)


def generate_message_id() -> str:
    """Generate a unique message ID."""
    return base64.b64encode(os.urandom(18)).decode().rstrip("=")


def generate_message_id_v3() -> str:
    """Generate a V3 message ID (hexadecimal)."""
    return os.urandom(8).hex().upper()


def timestamp_now() -> int:
    """Current Unix timestamp in seconds."""
    return int(time.time())


def generate_uuid() -> str:
    return str(uuid.uuid4())


def to_number(val: Any) -> int:
    if val is None:
        return 0
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    if hasattr(val, "toNumber"):
        return val.toNumber()
    return 0


def is_string_null_or_empty(value: str | None) -> bool:
    return not value


def get_key_author(key: dict | None, me_id: str = "me") -> str:
    if key is None:
        return ""
    if key.get("fromMe"):
        return me_id
    return (
        key.get("participantAlt")
        or key.get("remoteJidAlt")
        or key.get("participant")
        or key.get("remoteJid")
        or ""
    )


def encode_big_endian(value: int, n: int = 4) -> bytes:
    buf = bytearray(n)
    for i in range(n - 1, -1, -1):
        buf[i] = value & 0xFF
        value >>= 8
    return bytes(buf)


def generate_participant_hash_v2(participants: list[str]) -> str:
    participants_sorted = sorted(participants)
    h = hashlib.sha256("".join(participants_sorted).encode()).digest()
    return "2:" + base64.b64encode(h).decode()[:6]


def chunk_array(arr: list[T], size: int) -> list[list[T]]:
    return [arr[i:i + size] for i in range(0, len(arr), size)]


def exponential_backoff(attempt: int, base_ms: int = 250, max_ms: int = 60_000) -> int:
    return min(base_ms * (2 ** attempt), max_ms)


async def with_timeout(coro: Any, timeout_ms: int, label: str = "operation") -> Any:
    try:
        return await asyncio.wait_for(coro, timeout=timeout_ms / 1000.0)
    except asyncio.TimeoutError:
        raise TimeoutError(f"{label} timed out after {timeout_ms}ms")


def make_mutex() -> asyncio.Lock:
    """Create an asyncio lock (equivalent to mutex in JS)."""
    return asyncio.Lock()
