"""
Message building utilities.
Port of src/Utils/messages.ts
"""

from __future__ import annotations
import base64
import os
import time
from typing import Any

from .generics import generate_message_id, timestamp_now
from .jid import is_jid_group, is_jid_status_broadcast, jid_normalize


# ---------------------------------------------------------------------------
# Message content builders
# ---------------------------------------------------------------------------

def generate_wa_message_id() -> str:
    return "3EB0" + os.urandom(8).hex().upper()


def get_content_type(message: dict | None) -> str | None:
    """
    Get the actual message type key from a WAMessage content dict.
    Port of getContentType()
    """
    if message is None:
        return None
    for key in message:
        if key not in (
            "senderKeyDistributionMessage",
            "messageContextInfo",
            "deviceSentMessage",
        ):
            return key
    return None


def extract_message_content(message: dict | None) -> dict | None:
    """
    Unwrap ephemeral / view-once / device-sent message wrappers.
    Port of extractMessageContent()
    """
    if message is None:
        return None
    return (
        message.get("ephemeralMessage", {}).get("message")
        or message.get("viewOnceMessage", {}).get("message")
        or message.get("documentWithCaptionMessage", {}).get("message")
        or message.get("viewOnceMessageV2", {}).get("message")
        or message.get("viewOnceMessageV2Extension", {}).get("message")
        or message.get("editedMessage", {}).get("message")
        or message
    )


def normalize_message_content(message: dict | None) -> dict | None:
    """Port of normalizeMessageContent()"""
    if message is None:
        return None
    return extract_message_content(
        message.get("deviceSentMessage", {}).get("message") or message
    )


def generate_wa_message_from_content(
    jid: str,
    message: dict,
    options: dict | None = None,
) -> dict:
    """
    Wrap message content in full WAMessage envelope.
    Port of generateWAMessageFromContent().
    """
    options = options or {}
    key = {
        "remoteJid": jid,
        "fromMe": True,
        "id": generate_wa_message_id(),
    }
    if options.get("quoted"):
        quoted = options["quoted"]
        key["participant"] = quoted.get("key", {}).get("participant") or jid
    if is_jid_group(jid) or is_jid_status_broadcast(jid):
        if options.get("participant"):
            key["participant"] = options["participant"]

    now = timestamp_now()
    msg = {
        "key": key,
        "message": message,
        "messageTimestamp": options.get("timestamp", now),
        "status": 1,  # PENDING
    }
    if options.get("push_name"):
        msg["pushName"] = options["push_name"]
    return msg


def generate_wa_message(jid: str, content: dict, options: dict | None = None) -> dict:
    """
    Generate a full WAMessage from content spec.
    Port of generateWAMessage().
    """
    options = options or {}
    message = generate_wa_message_content(content, options)
    return generate_wa_message_from_content(jid, message, options)


def generate_wa_message_content(content: dict, options: dict | None = None) -> dict:
    """
    Convert user-facing content spec to WAMessage proto format.
    Port of generateWAMessageContent().
    """
    options = options or {}
    quoted = options.get("quoted")
    disappearing = options.get("disappearing_message_type")

    msg: dict = {}

    if "text" in content:
        text_msg: dict = {"text": content["text"]}
        if options.get("mentions"):
            text_msg["contextInfo"] = {
                "mentionedJid": options["mentions"],
            }
        if quoted:
            text_msg.setdefault("contextInfo", {})
            text_msg["contextInfo"]["quotedMessage"] = _build_quoted_message(quoted)
            text_msg["contextInfo"]["stanzaId"] = quoted.get("key", {}).get("id")
            text_msg["contextInfo"]["participant"] = quoted.get("key", {}).get("participant") or quoted.get("key", {}).get("remoteJid")
        msg["extendedTextMessage"] = text_msg

    elif "image" in content:
        media = dict(content["image"])
        if quoted:
            media.setdefault("contextInfo", {})["quotedMessage"] = _build_quoted_message(quoted)
        msg["imageMessage"] = media

    elif "video" in content:
        media = dict(content["video"])
        if content.get("gif"):
            media["gifPlayback"] = True
        if quoted:
            media.setdefault("contextInfo", {})["quotedMessage"] = _build_quoted_message(quoted)
        msg["videoMessage"] = media

    elif "audio" in content:
        audio = dict(content["audio"])
        if content.get("ptt"):
            audio["ptt"] = True
        msg["audioMessage"] = audio

    elif "document" in content:
        doc = dict(content["document"])
        if quoted:
            doc.setdefault("contextInfo", {})["quotedMessage"] = _build_quoted_message(quoted)
        msg["documentMessage"] = doc

    elif "sticker" in content:
        msg["stickerMessage"] = dict(content["sticker"])

    elif "location" in content:
        loc = content["location"]
        msg["locationMessage"] = {
            "degreesLatitude": loc.get("latitude", 0),
            "degreesLongitude": loc.get("longitude", 0),
            "name": loc.get("name"),
            "address": loc.get("address"),
            "url": loc.get("url"),
        }

    elif "contact" in content:
        c = content["contact"]
        msg["contactMessage"] = {
            "displayName": c.get("name") or c.get("displayName", ""),
            "vcard": c.get("vcard") or _build_vcard(c),
        }

    elif "contacts" in content:
        contacts = content["contacts"]
        msg["contactsArrayMessage"] = {
            "displayName": contacts.get("displayName", ""),
            "contacts": [
                {"vcard": _build_vcard(c)} for c in contacts.get("contacts", [])
            ],
        }

    elif "poll" in content:
        poll = content["poll"]
        msg["pollCreationMessage"] = {
            "name": poll.get("name", ""),
            "options": [
                {"optionName": o} if isinstance(o, str) else o
                for o in poll.get("options", [])
            ],
            "selectableOptionsCount": poll.get("selectable_count", 0),
        }

    elif "reaction" in content:
        reaction = content["reaction"]
        msg["reactionMessage"] = {
            "key": reaction.get("key"),
            "text": reaction.get("text", ""),
            "senderTimestampMs": int(time.time() * 1000),
        }

    elif "forward" in content:
        original = content["forward"]
        original_content = original.get("message", {})
        content_type = get_content_type(original_content)
        if content_type:
            inner = dict(original_content[content_type])
            inner.setdefault("contextInfo", {})["isForwarded"] = True
            inner["contextInfo"]["forwardingScore"] = original_content.get(content_type, {}).get("contextInfo", {}).get("forwardingScore", 0) + 1
            msg[content_type] = inner

    if options.get("view_once") and msg:
        content_type = get_content_type(msg)
        if content_type:
            msg = {"viewOnceMessage": {"message": msg}}

    if disappearing is not None and msg:
        content_type = get_content_type(msg)
        if content_type and content_type not in ("senderKeyDistributionMessage",):
            inner = msg.get(content_type, {})
            inner.setdefault("contextInfo", {})["expiration"] = disappearing
            msg[content_type] = inner

    return msg


def _build_quoted_message(msg: dict) -> dict:
    """Build context info quoted message reference."""
    return msg.get("message", {})


def _build_vcard(contact: dict) -> str:
    """Build a basic vCard from a contact dict."""
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{contact.get('name') or contact.get('fullName', '')}",
    ]
    if contact.get("phone"):
        lines.append(f"TEL;type=CELL;type=VOICE;waid={contact['phone'].replace('+','')}:{contact['phone']}")
    if contact.get("email"):
        lines.append(f"EMAIL:{contact['email']}")
    if contact.get("organization"):
        lines.append(f"ORG:{contact['organization']}")
    lines.append("END:VCARD")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Device detection
# ---------------------------------------------------------------------------

def get_device(message_id: str) -> str:
    """Detect device from message ID pattern. Port of getDevice()."""
    if not message_id:
        return "unknown"
    if message_id.startswith("3EB0") and len(message_id) == 20:
        return "web"
    if message_id.startswith("3A") and len(message_id) == 20:
        return "ios"
    if message_id.startswith("BAE5") and len(message_id) == 16:
        return "android"
    return "unknown"


# ---------------------------------------------------------------------------
# Receipt helpers
# ---------------------------------------------------------------------------

def get_receipt_type(key: dict) -> str:
    """Determine receipt type for a message key."""
    if key.get("fromMe"):
        return "sender"
    return "inactive"


def get_message_type(message: dict | None) -> str | None:
    """Identify broad message category for relay."""
    if message is None:
        return None
    content_type = get_content_type(message)
    if content_type in ("imageMessage", "videoMessage", "audioMessage",
                         "documentMessage", "stickerMessage"):
        return "media"
    if content_type == "reactionMessage":
        return "reaction"
    if content_type == "pollCreationMessage":
        return "poll"
    return "text"
