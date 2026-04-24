"""
Minimal protobuf encoder for WhatsApp handshake messages.
Implements only the fields needed for HandshakeMessage and ClientPayload.
"""

from __future__ import annotations
import hashlib
from ..baileys.crypto.core import encode_big_endian

# Re-export for convenience
from .crypto.core import encode_big_endian


# ---------------------------------------------------------------------------
# Primitive protobuf encoding helpers
# ---------------------------------------------------------------------------

def _varint(n: int) -> bytes:
    """Encode an unsigned integer as a protobuf varint."""
    if n == 0:
        return b"\x00"
    result = bytearray()
    while n > 0:
        bits = n & 0x7F
        n >>= 7
        result.append(bits | (0x80 if n else 0))
    return bytes(result)


def _tag(field_num: int, wire_type: int) -> bytes:
    return _varint((field_num << 3) | wire_type)


def _f_varint(field_num: int, value: int) -> bytes:
    """Encode a varint field (wire type 0): bool, enum, uint32/64."""
    if value == 0:
        return b""
    return _tag(field_num, 0) + _varint(value)


def _f_bool(field_num: int, value: bool) -> bytes:
    return _tag(field_num, 0) + _varint(1 if value else 0)


def _f_bytes(field_num: int, data: bytes) -> bytes:
    """Encode a length-delimited field (wire type 2): bytes, string, message."""
    if not data and data != b"":
        return b""
    return _tag(field_num, 2) + _varint(len(data)) + data


def _f_str(field_num: int, s: str) -> bytes:
    return _f_bytes(field_num, s.encode("utf-8"))


def _f_msg(field_num: int, msg_bytes: bytes) -> bytes:
    return _f_bytes(field_num, msg_bytes)


# ---------------------------------------------------------------------------
# HandshakeMessage  (WAProto.proto)
# ---------------------------------------------------------------------------
# message HandshakeMessage {
#     optional ClientHello  clientHello  = 2;
#     optional ServerHello  serverHello  = 3;
#     optional ClientFinish clientFinish = 4;
# }
# message ClientHello  { optional bytes ephemeral=1; optional bytes static=2; optional bytes payload=3; }
# message ClientFinish { optional bytes static=1;    optional bytes payload=2; }
# message ServerHello  { optional bytes ephemeral=1; optional bytes static=2;  optional bytes payload=3; }

def encode_client_hello(ephemeral_pub: bytes) -> bytes:
    """HandshakeMessage with clientHello.ephemeral set."""
    client_hello = _f_bytes(1, ephemeral_pub)        # ClientHello.ephemeral = field 1
    return _f_msg(2, client_hello)                    # HandshakeMessage.clientHello = field 2


def encode_client_finish(enc_static: bytes, enc_payload: bytes) -> bytes:
    """HandshakeMessage with clientFinish.static and clientFinish.payload."""
    client_finish = _f_bytes(1, enc_static) + _f_bytes(2, enc_payload)
    return _f_msg(4, client_finish)                   # HandshakeMessage.clientFinish = field 4


def decode_server_hello(data: bytes) -> dict:
    """
    Parse HandshakeMessage bytes → {ephemeral, static, payload}.
    HandshakeMessage.serverHello is field 3.
    ServerHello: ephemeral=1, static=2, payload=3.
    """
    def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
        result, shift = 0, 0
        while True:
            b = buf[pos]; pos += 1
            result |= (b & 0x7F) << shift
            if not (b & 0x80):
                return result, pos
            shift += 7

    def _read_field(buf: bytes, pos: int) -> tuple[int, int, bytes]:
        tag, pos = _read_varint(buf, pos)
        wire = tag & 7
        fn = tag >> 3
        if wire == 2:
            ln, pos = _read_varint(buf, pos)
            return fn, pos + ln, buf[pos:pos + ln]
        elif wire == 0:
            v, pos = _read_varint(buf, pos)
            return fn, pos, _varint(v)
        return fn, pos, b""

    # Outer: find field 3 = serverHello
    pos, server_hello_bytes = 0, b""
    while pos < len(data):
        fn, pos, val = _read_field(data, pos)
        if fn == 3:
            server_hello_bytes = val
            break

    result = {}
    pos = 0
    while pos < len(server_hello_bytes):
        fn, pos, val = _read_field(server_hello_bytes, pos)
        if fn == 1: result["ephemeral"] = val
        elif fn == 2: result["static"] = val
        elif fn == 3: result["payload"] = val
    return result


# ---------------------------------------------------------------------------
# ClientPayload  (for the encrypted payload inside ClientFinish)
# ---------------------------------------------------------------------------
# Fields used for registration:
#   passive=3(bool), connectType=12(varint,1=WIFI_UNKNOWN), connectReason=13(varint,1=USER_ACTIVATED),
#   userAgent=5(msg), webInfo=6(msg), devicePairingData=19(msg), pull=33(bool)
# Fields used for login:
#   username=1(uint64), passive=3(bool,true), device=18(uint32),
#   connectType=12, connectReason=13, userAgent=5, webInfo=6, pull=33(bool,true)

def _encode_app_version(primary: int, secondary: int, tertiary: int) -> bytes:
    return (
        _f_varint(1, primary) +
        _f_varint(2, secondary) +
        _f_varint(3, tertiary)
    )


def _encode_user_agent(version: tuple) -> bytes:
    # Platform.WEB = 14, ReleaseChannel.RELEASE = 0
    app_ver = _encode_app_version(version[0], version[1], version[2])
    return (
        _f_varint(1, 14) +          # platform = WEB
        _f_msg(2, app_ver) +        # appVersion
        _f_str(3, "000") +          # mcc
        _f_str(4, "000") +          # mnc
        _f_str(5, "0.1") +          # osVersion
        _f_str(7, "Desktop") +      # device
        _f_str(8, "0.1") +          # osBuildNumber
        _f_varint(10, 0) +          # releaseChannel = RELEASE
        _f_str(11, "en") +          # localeLanguageIso6391
        _f_str(12, "US")            # localeCountryIso31661Alpha2
    )


def _encode_web_info() -> bytes:
    # WebSubPlatform.WEB_BROWSER = 0
    return _f_varint(4, 0)


def _encode_device_props(browser: tuple, sync_full_history: bool) -> bytes:
    """Encode DeviceProps for registration."""
    # PlatformType: CHROME=0, FIREFOX=1, IE=2, OPERA=3, SAFARI=4, EDGE=5
    platform_map = {
        "Chrome": 0, "Firefox": 1, "Safari": 4, "Edge": 5,
        "Opera": 3, "Desktop": 0,
    }
    platform_type = platform_map.get(browser[1], 0)

    version_bytes = (
        _f_varint(1, 10) +
        _f_varint(2, 15) +
        _f_varint(3, 7)
    )
    history_config = (
        _f_varint(3, 10240) +         # storageQuotaMb
        _f_bool(4, True) +            # inlineInitialPayloadInE2EeMsg
        _f_bool(7, True) +            # supportBotUserAgentChatHistory
        _f_bool(8, True) +            # supportCagReactionsAndPolls
        _f_bool(9, True) +            # supportBizHostedMsg
        _f_bool(10, True) +           # supportRecentSyncChunkMessageCountTuning
        _f_bool(11, True) +           # supportHostedGroupMsg
        _f_bool(12, True) +           # supportFbidBotChatHistory
        _f_bool(14, True)             # supportMessageAssociation
    )
    return (
        _f_str(1, browser[0]) +       # os
        _f_msg(2, version_bytes) +    # version
        _f_varint(3, platform_type) + # platformType
        _f_bool(4, sync_full_history) +
        _f_msg(5, history_config)     # historySyncConfig
    )


def encode_registration_payload(creds: dict, config: dict) -> bytes:
    """Encode ClientPayload for a new device registration."""
    version = config.get("version", (2, 3000, 1035194821))
    browser = config.get("browser", ("Ubuntu", "Chrome", "20.0.04"))
    sync_full = config.get("sync_full_history", False)

    signed_pre_key = creds["signedPreKey"]
    signed_identity_key = creds["signedIdentityKey"]
    reg_id = creds["registrationId"]

    ver_str = ".".join(str(v) for v in version)
    build_hash = hashlib.md5(ver_str.encode()).digest()

    device_props_bytes = _encode_device_props(browser, sync_full)

    pairing_data = (
        _f_bytes(1, encode_big_endian(reg_id, 4)) +          # eRegid
        _f_bytes(2, bytes([5])) +                             # eKeytype (KEY_BUNDLE_TYPE)
        _f_bytes(3, signed_identity_key["public"]) +          # eIdent
        _f_bytes(4, encode_big_endian(signed_pre_key["keyId"], 3)) +  # eSkeyId
        _f_bytes(5, signed_pre_key["keyPair"]["public"]) +    # eSkeyVal
        _f_bytes(6, signed_pre_key["signature"]) +            # eSkeySig
        _f_bytes(7, build_hash) +                             # buildHash
        _f_bytes(8, device_props_bytes)                       # deviceProps
    )

    return (
        _f_bool(3, False) +                                   # passive = false
        _f_msg(5, _encode_user_agent(version)) +              # userAgent
        _f_msg(6, _encode_web_info()) +                       # webInfo
        _f_varint(12, 1) +                                    # connectType = WIFI_UNKNOWN
        _f_varint(13, 1) +                                    # connectReason = USER_ACTIVATED
        _f_msg(19, pairing_data) +                            # devicePairingData
        _f_bool(33, False)                                    # pull = false
    )


def encode_login_payload(creds: dict, config: dict) -> bytes:
    """Encode ClientPayload for resuming an existing session."""
    from .utils.jid import jid_decode
    version = config.get("version", (2, 3000, 1035194821))

    me = creds.get("me", {}) or {}
    jid = me.get("id", "")
    decoded = jid_decode(jid) if jid else None

    username = int(decoded.user) if decoded and decoded.user else 0
    device = decoded.device or 0

    return (
        _f_varint(1, username) +                              # username
        _f_bool(3, True) +                                    # passive = true
        _f_msg(5, _encode_user_agent(version)) +              # userAgent
        _f_msg(6, _encode_web_info()) +                       # webInfo
        _f_varint(12, 1) +                                    # connectType = WIFI_UNKNOWN
        _f_varint(13, 1) +                                    # connectReason = USER_ACTIVATED
        _f_varint(18, device) +                               # device
        _f_bool(33, True)                                     # pull = true
    )
