"""
Default configuration constants.
Port of src/Defaults/index.ts
"""

import base64

WA_VERSION = (2, 3000, 1035194821)

DEFAULT_ORIGIN = "https://web.whatsapp.com"
DEFAULT_BROWSER = ("Ubuntu", "Chrome", "20.0.04")
WA_WEB_SOCKET_URL = "wss://web.whatsapp.com/ws/chat"

NOISE_MODE = "Noise_XX_25519_AESGCM_SHA256\x00\x00\x00\x00"
# b"WA\x06\x03"  — 'W'=87, 'A'=65, protocol version=6, dict version=3
NOISE_WA_HEADER = bytes([87, 65, 6, 3])
NOISE_HEADER = NOISE_WA_HEADER   # alias kept for compatibility
WA_DICT_VERSION = 3

KEY_BUNDLE_TYPE = bytes([5])  # version prefix for Curve25519 public keys

# Pre-key thresholds
MIN_PREKEY_COUNT = 5
INITIAL_PREKEY_COUNT = 812

# Retry config
MAX_RECONNECT_ATTEMPTS = 5
RECONNECT_DELAY_MS = 250

# Timeouts (ms)
DEFAULT_QUERY_TIMEOUT_MS = 60_000
CONNECT_TIMEOUT_MS = 20_000
KEEP_ALIVE_INTERVAL_MS = 30_000
UPLOAD_TIMEOUT_MS = 30_000
HISTORY_SYNC_STALL_TIMEOUT_MS = 120_000

# Message retry
MAX_MSG_RETRY_COUNT = 5
MSG_RETRY_CACHE_DURATION_MS = 3_600_000     # 1 hour
CALL_OFFER_CACHE_DURATION_MS = 300_000       # 5 min
SIGNAL_STORE_CACHE_TTL_MS = 300_000          # 5 min
USER_DEVICES_CACHE_TTL_MS = 300_000          # 5 min

# Status message expiry
STATUS_EXPIRY_MS = 86_400_000               # 24 hours

# Placeholder resend max age
PLACEHOLDER_RESEND_MAX_AGE_MS = 14 * 86_400_000  # 14 days

# WA certificate authority public key (well-known)
WA_CERT_DETAILS = {
    "NOISE_INTERMEDIATE": bytes.fromhex(
        "0a2408001220ede78c7d38bfc60a4f86af8f2b3d80f60fabe76e9b"
        "77aca94ae66d7ad64b14c21220a18fd2b285b9c7fa37e83a1d65e5"
        "a46e45f1a03f5f5ba7c7ec0c2e4a09bb8f"
    ),
}

# HTTP codes that mean unauthorized
UNAUTHORIZED_CODES = {401, 403, 419}

# Media HKDF keys (used for media upload/download encryption)
MEDIA_HKDF_KEY_MAPPING = {
    "audio": "Audio",
    "document": "Document",
    "gif": "Video",
    "image": "Image",
    "ppic": "",
    "product": "Image",
    "ptt": "Audio",
    "sticker": "Image",
    "video": "Video",
    "thumbnail-document": "Thumbnail-Document",
    "thumbnail-image": "Thumbnail-Image",
    "thumbnail-link": "Thumbnail-Link",
    "thumbnail-video": "Thumbnail-Video",
    "thumbnail-gif": "Thumbnail-GIF",
    "md-msg-hist": "History",
    "md-app-state": "App State",
    "md-app-icon": "App State",
    "product-catalog-image": "Product Image",
    "payment-bg-image": "Payment Background Image",
}

MEDIA_UPLOAD_HOSTNAMES = [
    "media-mxp1-1.cdn.whatsapp.net",
    "media-lga3-1.cdn.whatsapp.net",
    "media-eze1-1.cdn.whatsapp.net",
]

# Default socket configuration
DEFAULT_SOCKET_CONFIG = {
    "version": WA_VERSION,
    "browser": DEFAULT_BROWSER,
    "wa_web_socket_url": WA_WEB_SOCKET_URL,
    "connect_timeout_ms": CONNECT_TIMEOUT_MS,
    "keep_alive_interval_ms": KEEP_ALIVE_INTERVAL_MS,
    "query_timeout_ms": DEFAULT_QUERY_TIMEOUT_MS,
    "default_query_timeout_ms": DEFAULT_QUERY_TIMEOUT_MS,
    "retry_request_delay_ms": RECONNECT_DELAY_MS,
    "max_msg_retry_count": MAX_MSG_RETRY_COUNT,
    "log_msgs_before_conn": True,
    "mark_online_on_connect": True,
    "fire_init_queries": True,
    "sync_full_history": False,
    "print_qr_in_terminal": False,
    "mobile": False,
    "patch_message_before_sending": None,
    "should_ignore_jid": None,
    "custom_upload_hosts": [],
    "logger": None,
    "message": None,
    "cached_group_metadata": None,
    "count_connections": 0,
}
