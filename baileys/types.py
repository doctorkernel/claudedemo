"""
Core type definitions.
Port of src/Types/index.ts and related type files.
"""

from __future__ import annotations
import time
from dataclasses import dataclass, field
from enum import IntEnum, auto
from typing import Any, Callable, Coroutine, Optional


# ---------------------------------------------------------------------------
# Disconnect reasons
# ---------------------------------------------------------------------------

class DisconnectReason(IntEnum):
    CONNECTION_CLOSED = 428
    CONNECTION_LOST = 408
    TIMED_OUT = 408
    LOGGED_OUT = 401
    BAD_SESSION = 500
    RESTART_REQUIRED = 515
    MULTI_DEVICE_MISMATCH = 411


# ---------------------------------------------------------------------------
# Connection state
# ---------------------------------------------------------------------------

@dataclass
class ConnectionState:
    connection: str = "close"           # "open" | "connecting" | "close"
    last_disconnect: dict | None = None
    isNewLogin: bool = False
    qr: str | None = None
    received_pending_notifications: bool = False
    legacy: bool = False
    isOnline: bool | None = None


# ---------------------------------------------------------------------------
# Auth credentials
# ---------------------------------------------------------------------------

@dataclass
class SignalIdentity:
    identifier: dict = field(default_factory=dict)
    identifierKey: bytes = b""


@dataclass
class AuthenticationCreds:
    noiseKey: dict = field(default_factory=dict)       # {private, public}
    pairingEphemeralKeyPair: dict = field(default_factory=dict)
    signedIdentityKey: dict = field(default_factory=dict)
    signedPreKey: dict = field(default_factory=dict)
    registrationId: int = 0
    advSecretKey: str = ""
    nextPreKeyId: int = 1
    firstUnuploadedPreKeyId: int = 1
    serverHasPreKeys: bool = False
    account: dict | None = None
    me: dict | None = None
    signalIdentities: list = field(default_factory=list)
    myAppStateKeyId: str | None = None
    firstAppStateSyncWindowMs: int | None = None
    accountSyncCounter: int = 0
    accountSettings: dict = field(default_factory=lambda: {"unarchiveChats": False})
    deviceId: str = ""
    phoneId: str = ""
    identityId: bytes = b""
    registered: bool = False
    backupToken: bytes = b""
    registration: dict = field(default_factory=dict)
    pairingCode: str | None = None
    lastPropHash: str | None = None
    routingInfo: bytes | None = None
    pairingCodes: list = field(default_factory=list)
    lid: dict | None = None
    lidPid: int | None = None


# ---------------------------------------------------------------------------
# Message types
# ---------------------------------------------------------------------------

@dataclass
class WAMessageKey:
    remoteJid: str | None = None
    fromMe: bool | None = None
    id: str | None = None
    participant: str | None = None


@dataclass
class WAMessage:
    key: WAMessageKey = field(default_factory=WAMessageKey)
    message: dict | None = None
    messageTimestamp: int | None = None
    status: int | None = None
    participant: str | None = None
    pushName: str | None = None


@dataclass
class WAMessageContent:
    """Helper for building message content."""
    text: str | None = None
    image: dict | None = None
    video: dict | None = None
    audio: dict | None = None
    document: dict | None = None
    sticker: dict | None = None
    location: dict | None = None
    contact: dict | None = None
    contacts: dict | None = None
    poll: dict | None = None
    reaction: dict | None = None
    forward: dict | None = None
    quoted: "WAMessage | None" = None
    mentions: list[str] = field(default_factory=list)
    viewOnce: bool = False
    disappearing_message_type: int | None = None
    edit: str | None = None


# ---------------------------------------------------------------------------
# Chat / contact types
# ---------------------------------------------------------------------------

@dataclass
class Chat:
    id: str = ""
    name: str | None = None
    description: str | None = None
    unread_count: int = 0
    timestamp: int = 0
    archived: bool = False
    pinned: int | None = None
    mute_expiration: int | None = None
    ephemeral_expiration: int | None = None
    ephemeral_setting_timestamp: int | None = None
    not_spam: bool | None = None
    read_only: bool | None = None
    last_message_recv: int | None = None


@dataclass
class Contact:
    id: str = ""
    name: str | None = None
    notify: str | None = None
    verified_name: str | None = None
    img_url: str | None = None
    status: str | None = None


# ---------------------------------------------------------------------------
# Group types
# ---------------------------------------------------------------------------

@dataclass
class GroupParticipant:
    id: str = ""
    admin: str | None = None   # "admin" | "superadmin" | None


@dataclass
class GroupMetadata:
    id: str = ""
    owner: str | None = None
    subject: str = ""
    subject_time: int | None = None
    creation: int | None = None
    desc: str | None = None
    desc_id: str | None = None
    restrict: bool = False
    announce: bool = False
    join_approval_mode: bool = False
    member_add_mode: str | None = None
    participants: list[GroupParticipant] = field(default_factory=list)
    ephemeral_duration: int | None = None
    invite_code: str | None = None


# ---------------------------------------------------------------------------
# Socket config
# ---------------------------------------------------------------------------

@dataclass
class UserFacingSocketConfig:
    auth: "AuthState | None" = None
    print_qr_in_terminal: bool = False
    mobile: bool = False
    browser: tuple = ("Ubuntu", "Chrome", "20.0.04")
    wa_web_socket_url: str = "wss://web.whatsapp.com/ws/chat"
    connect_timeout_ms: int = 20_000
    keep_alive_interval_ms: int = 30_000
    query_timeout_ms: int = 60_000
    default_query_timeout_ms: int = 60_000
    retry_request_delay_ms: int = 250
    max_msg_retry_count: int = 5
    log_msgs_before_conn: bool = True
    mark_online_on_connect: bool = True
    fire_init_queries: bool = True
    sync_full_history: bool = False
    patch_message_before_sending: Callable | None = None
    should_ignore_jid: Callable | None = None
    custom_upload_hosts: list = field(default_factory=list)
    logger: Any = None
    message: Callable | None = None  # getMessage callback
    cached_group_metadata: Callable | None = None
    version: tuple = (2, 3000, 1035194821)
    count_connections: int = 0


# ---------------------------------------------------------------------------
# Auth state
# ---------------------------------------------------------------------------

@dataclass
class SignalKeyStore:
    get: Callable = None
    set: Callable = None
    clear: Callable | None = None


@dataclass
class AuthState:
    creds: AuthenticationCreds = field(default_factory=AuthenticationCreds)
    keys: Any = None  # SignalKeyStore implementation


# ---------------------------------------------------------------------------
# Presence
# ---------------------------------------------------------------------------

class WAPresence:
    UNAVAILABLE = "unavailable"
    AVAILABLE = "available"
    COMPOSING = "composing"
    RECORDING = "recording"
    PAUSED = "paused"


# ---------------------------------------------------------------------------
# Chat modification types
# ---------------------------------------------------------------------------

@dataclass
class ChatModification:
    archive: bool | None = None
    mute: int | None = None       # timestamp in ms, 0 = unmute
    pin: bool | None = None
    mark_read: bool | None = None
    delete: bool | None = None
    clear: dict | None = None
    star: dict | None = None
    disappearing_messages_in_chat: int | bool | None = None


# ---------------------------------------------------------------------------
# Media types
# ---------------------------------------------------------------------------

MEDIA_HKDF_KEY_MAPPING = {
    "image": "Image",
    "video": "Video",
    "document": "Document",
    "audio": "Audio",
    "sticker": "Image",
    "thumbnail-image": "Thumbnail-Image",
    "thumbnail-document": "Thumbnail-Document",
    "thumbnail-video": "Thumbnail-Video",
    "thumbnail-link": "Thumbnail-Link",
    "md-msg-hist": "History",
    "md-app-state": "App State",
    "product-catalog-image": "Product Image",
    "payment-bg-image": "Payment Background Image",
}

MEDIA_MIME_TYPES = {
    "image": "image/jpeg",
    "video": "video/mp4",
    "document": "application/octet-stream",
    "audio": "audio/ogg; codecs=opus",
    "sticker": "image/webp",
}
