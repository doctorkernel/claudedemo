"""
Baileys — Python port of the @whiskeysockets/baileys WhatsApp Web API.

Usage:
    from baileys import make_wa_socket, use_multi_file_auth_state

    async def main():
        state, save_creds = await use_multi_file_auth_state("auth_info")

        sock = make_wa_socket({
            "auth": state,
            "print_qr_in_terminal": True,
        })

        @sock.ev.on("connection.update")
        async def on_connection(update):
            if update.get("connection") == "open":
                print("Connected!")

        @sock.ev.on("messages.upsert")
        async def on_message(payload):
            for msg in payload.get("messages", []):
                print("New message:", msg)

        sock.ev.on("creds.update", save_creds)

        await sock.connect()
"""

from .socket import WAFullSocket
from .auth import use_multi_file_auth_state, init_auth_creds, BufferJSON
from .store import make_in_memory_store, InMemoryStore
from .events import BaileysEventEmitter
from .defaults import (
    WA_VERSION,
    DEFAULT_BROWSER,
    WA_WEB_SOCKET_URL,
    DEFAULT_SOCKET_CONFIG,
)
from .types import (
    DisconnectReason,
    ConnectionState,
    WAMessage,
    WAMessageKey,
    WAMessageContent,
    Chat,
    Contact,
    GroupMetadata,
    GroupParticipant,
    AuthState,
    UserFacingSocketConfig,
    WAPresence,
    ChatModification,
    MEDIA_HKDF_KEY_MAPPING,
)
from .utils import (
    jid_decode,
    jid_normalize,
    jid_encode,
    jid_user,
    jid_server,
    is_jid_user,
    is_jid_group,
    is_jid_broadcast,
    is_jid_status_broadcast,
    is_lid_user,
    is_newsletter_jid,
    S_WHATSAPP_NET,
    G_US,
    STATUS_JID,
    generate_message_id,
    generate_uuid,
    timestamp_now,
    get_content_type,
    extract_message_content,
    generate_wa_message,
)
from .crypto import (
    KeyPair,
    Curve,
    sha256,
    hkdf,
    aes_encrypt_gcm,
    aes_decrypt_gcm,
)


def make_wa_socket(config: dict) -> WAFullSocket:
    """
    Create a WhatsApp socket instance.
    Equivalent to makeWASocket() in Baileys.

    Args:
        config: Socket configuration dict. Supported keys:
            auth          - Auth state from use_multi_file_auth_state()
            print_qr_in_terminal - bool (default False)
            browser       - tuple (name, browser, version)
            wa_web_socket_url - str (WS server URL)
            connect_timeout_ms - int
            keep_alive_interval_ms - int
            mark_online_on_connect - bool
            fire_init_queries - bool
            sync_full_history - bool
            message       - async fn(key) -> WAMessage | None (for message store)
            cached_group_metadata - async fn(jid) -> GroupMetadata | None
            patch_message_before_sending - async fn(msg, jid) -> msg
            should_ignore_jid - fn(jid) -> bool
            logger        - logging.Logger instance

    Returns:
        WAFullSocket instance
    """
    merged = {**DEFAULT_SOCKET_CONFIG, **config}
    return WAFullSocket(merged)


__all__ = [
    # Factory
    "make_wa_socket",
    # Auth
    "use_multi_file_auth_state",
    "init_auth_creds",
    "BufferJSON",
    # Store
    "make_in_memory_store",
    "InMemoryStore",
    # Events
    "BaileysEventEmitter",
    # Socket
    "WAFullSocket",
    # Defaults
    "WA_VERSION",
    "DEFAULT_BROWSER",
    "WA_WEB_SOCKET_URL",
    "DEFAULT_SOCKET_CONFIG",
    # Types
    "DisconnectReason",
    "ConnectionState",
    "WAMessage",
    "WAMessageKey",
    "WAMessageContent",
    "Chat",
    "Contact",
    "GroupMetadata",
    "GroupParticipant",
    "AuthState",
    "UserFacingSocketConfig",
    "WAPresence",
    "ChatModification",
    "MEDIA_HKDF_KEY_MAPPING",
    # JID utils
    "jid_decode",
    "jid_normalize",
    "jid_encode",
    "jid_user",
    "jid_server",
    "is_jid_user",
    "is_jid_group",
    "is_jid_broadcast",
    "is_jid_status_broadcast",
    "is_lid_user",
    "is_newsletter_jid",
    "S_WHATSAPP_NET",
    "G_US",
    "STATUS_JID",
    # Message utils
    "generate_message_id",
    "generate_uuid",
    "timestamp_now",
    "get_content_type",
    "extract_message_content",
    "generate_wa_message",
    # Crypto
    "KeyPair",
    "Curve",
    "sha256",
    "hkdf",
    "aes_encrypt_gcm",
    "aes_decrypt_gcm",
]
