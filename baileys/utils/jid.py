"""
JID (Jabber ID) utilities.
Port of src/WABinary/jid-utils.ts
"""

from __future__ import annotations
import re
from dataclasses import dataclass

S_WHATSAPP_NET = "s.whatsapp.net"
G_US = "g.us"
BROADCAST = "broadcast"
STATUS_JID = "status@broadcast"
LID_SUFFIX = "@lid"
NEWS_LETTER_SUFFIX = "@newsletter"
PSA_WID = "0@s.whatsapp.net"
OFFICIAL_BIZ_JID = "16505361212@c.us"
SERVER_JID = "server@c.us"
BIZ_JID_PREFIX = "@c.us"


@dataclass
class FullJid:
    server: str
    user: str | None = None
    device: int | None = None
    domainType: int | None = None


def jid_decode(jid: str | None) -> FullJid | None:
    """Decode a JID string. Port of jidDecode()."""
    if not jid:
        return None
    if ":" in jid and "@" in jid:
        # device JID: user:device@server
        at_idx = jid.rindex("@")
        server = jid[at_idx + 1:]
        user_device = jid[:at_idx]
        colon_idx = user_device.index(":")
        user = user_device[:colon_idx]
        device = int(user_device[colon_idx + 1:])
        return FullJid(server=server, user=user, device=device)
    elif "@" in jid:
        at_idx = jid.rindex("@")
        return FullJid(server=jid[at_idx + 1:], user=jid[:at_idx])
    return FullJid(server=jid)


def jid_normalize(jid: str) -> str:
    """Normalize a JID (strip device component). Port of jidNormalizedUser()."""
    decoded = jid_decode(jid)
    if decoded is None:
        return jid
    if decoded.server == "c.us":
        return f"{decoded.user}@{S_WHATSAPP_NET}"
    return f"{decoded.user}@{decoded.server}" if decoded.user else decoded.server


def jid_encode(user: str, server: str, device: int | None = None) -> str:
    """Construct a JID string."""
    if device is not None:
        return f"{user}:{device}@{server}"
    return f"{user}@{server}"


def is_jid_user(jid: str) -> bool:
    return jid.endswith(f"@{S_WHATSAPP_NET}") or jid.endswith("@c.us")


def is_jid_group(jid: str) -> bool:
    return jid.endswith(f"@{G_US}")


def is_jid_broadcast(jid: str) -> bool:
    return jid.endswith(f"@{BROADCAST}")


def is_jid_status_broadcast(jid: str) -> bool:
    return jid == STATUS_JID


def is_lid_user(jid: str) -> bool:
    return jid.endswith(LID_SUFFIX)


def is_newsletter_jid(jid: str) -> bool:
    return jid.endswith(NEWS_LETTER_SUFFIX)


def jid_user(jid: str) -> str:
    """Extract user part of a JID."""
    decoded = jid_decode(jid)
    return decoded.user or "" if decoded else ""


def jid_server(jid: str) -> str:
    decoded = jid_decode(jid)
    return decoded.server if decoded else ""


def are_jid_same_user(jid1: str, jid2: str) -> bool:
    return jid_user(jid1) == jid_user(jid2)


def extract_device_jids(node_content: list, my_jid: str, include_me: bool = False) -> list[str]:
    """Extract all device JIDs from a device-list node."""
    result = []
    my_user = jid_user(my_jid)
    for item in node_content:
        if not isinstance(item, dict) or item.get("tag") != "device":
            continue
        user = item.get("attrs", {}).get("jid", "")
        if not include_me and jid_user(user) == my_user:
            continue
        result.append(user)
    return result
