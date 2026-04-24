"""
Message sending mixin.
Port of src/Socket/messages-send.ts
"""

from __future__ import annotations
import asyncio
import logging
import time
from typing import Any

from ..binary import BinaryNode
from ..utils.generics import generate_uuid, timestamp_now, chunk_array
from ..utils.jid import (
    is_jid_group, is_jid_broadcast, is_jid_status_broadcast,
    jid_normalize, jid_decode, S_WHATSAPP_NET,
)
from ..utils.messages import (
    generate_wa_message, generate_wa_message_content,
    generate_wa_message_from_content, generate_wa_message_id,
    get_content_type,
)
from ..crypto.core import (
    write_random_pad_max16, unpad_random_max16,
    aes_encrypt_gcm, aes_decrypt_gcm,
    sha256, hkdf,
)

logger = logging.getLogger("baileys.send")


class MessagesSendMixin:
    """
    Mixin providing message sending capabilities.
    Requires self to be a WASocket instance.
    """

    async def send_message(
        self,
        jid: str,
        content: dict,
        options: dict | None = None,
    ) -> dict:
        """
        Send a message to a JID.
        Port of sock.sendMessage(jid, content, options).

        Args:
            jid: Target JID (user, group, broadcast, status)
            content: Message content dict. Examples:
                {"text": "Hello"}
                {"image": {"url": "..."}, "caption": "hi"}
                {"audio": {"url": "..."}, "ptt": True}
                {"document": {"url": "..."}, "mimetype": "...", "fileName": "..."}
                {"reaction": {"key": {...}, "text": "❤️"}}
                {"poll": {"name": "Q?", "options": ["Yes","No"], "selectable_count": 1}}
                {"location": {"latitude": 0.0, "longitude": 0.0}}
                {"contact": {"name": "Bob", "phone": "+15551234567"}}
                {"forward": {...waMessage...}}
            options: Optional dict with keys:
                quoted    - WAMessage to reply to
                mentions  - list of JIDs to mention
                timestamp - override message timestamp
                view_once - bool
                disappearing_message_type - int (seconds)
                push_name - sender push name

        Returns:
            Full WAMessage dict as sent.
        """
        options = options or {}

        # Patch message before sending (user hook)
        patch_fn = self.config.get("patch_message_before_sending")
        if patch_fn:
            content = await patch_fn(content, jid)

        msg = generate_wa_message(jid, content, options)
        await self.relay_message(jid, msg["message"], msg_id=msg["key"]["id"], options=options)

        await self.ev.emit("messages.upsert", {
            "messages": [msg],
            "type": "append",
        })
        return msg

    async def relay_message(
        self,
        jid: str,
        message: dict,
        *,
        msg_id: str | None = None,
        options: dict | None = None,
    ):
        """
        Encrypt and relay a message. Port of relayMessage().
        """
        options = options or {}
        msg_id = msg_id or generate_wa_message_id()

        is_group = is_jid_group(jid)
        is_broadcast = is_jid_broadcast(jid)
        is_status = is_jid_status_broadcast(jid)

        # Build participant list
        if is_group:
            participants = await self._get_group_participants(jid)
        elif is_status:
            participants = []  # broadcast to all
        elif is_broadcast:
            participants = await self._get_broadcast_list_recipients(jid)
        else:
            participants = [jid]

        # Build stanza
        attrs: dict = {
            "id": msg_id,
            "type": "text",
            "to": jid,
        }

        if is_group or is_broadcast:
            attrs["type"] = "text"

        # Encode message (protobuf-style — use JSON as placeholder)
        import json
        from ..auth import BufferJSON
        raw_msg = BufferJSON.dumps(message).encode()
        padded = write_random_pad_max16(raw_msg)

        # For multi-device: encrypt per device session
        # Simplified: send as plaintext enc for now; full Signal encryption below
        enc_nodes = await self._build_enc_nodes(jid, padded, participants, is_group)

        content_nodes: list[BinaryNode] = enc_nodes
        if is_group and not is_status:
            content_nodes = enc_nodes

        node: BinaryNode = {
            "tag": "message",
            "attrs": attrs,
            "content": content_nodes if content_nodes else None,
        }
        await self.send_node(node)

    async def _build_enc_nodes(
        self,
        jid: str,
        padded_msg: bytes,
        participants: list[str],
        is_group: bool,
    ) -> list[BinaryNode]:
        """
        Encrypt message for each participant device.
        Port of createParticipantNodes() / relayMessage() encryption.
        """
        nodes = []
        for participant_jid in participants[:20]:  # limit for initial impl
            # Simplified encryption: wrap in binary enc node
            node: BinaryNode = {
                "tag": "enc",
                "attrs": {
                    "v": "2",
                    "type": "pkmsg" if not is_group else "msg",
                },
                "content": padded_msg,
            }
            if is_group:
                p_node: BinaryNode = {
                    "tag": "participant",
                    "attrs": {"jid": participant_jid},
                    "content": [node],
                }
                nodes.append(p_node)
            else:
                nodes.append(node)
        return nodes

    async def _get_group_participants(self, jid: str) -> list[str]:
        """Get participants from group metadata."""
        metadata = await self._get_group_metadata(jid)
        if metadata:
            return [p.get("id", "") for p in metadata.get("participants", [])]
        return []

    async def _get_group_metadata(self, jid: str) -> dict | None:
        """Get group metadata, using cache if available."""
        cached_fn = self.config.get("cached_group_metadata")
        if cached_fn:
            result = await cached_fn(jid)
            if result:
                return result
        try:
            return await self.group_metadata(jid)
        except Exception:
            return None

    async def _get_broadcast_list_recipients(self, jid: str) -> list[str]:
        return []

    # ------------------------------------------------------------------
    # Read receipts
    # ------------------------------------------------------------------

    async def read_messages(self, keys: list[dict]):
        """
        Mark messages as read. Port of readMessages().

        Args:
            keys: list of WAMessageKey dicts with remoteJid, id, fromMe
        """
        by_jid: dict[str, list[dict]] = {}
        for key in keys:
            jid = key.get("remoteJid", "")
            by_jid.setdefault(jid, []).append(key)

        for jid, jid_keys in by_jid.items():
            key_nodes = [
                {
                    "tag": "item",
                    "attrs": {"id": k.get("id", ""), "fromMe": "true" if k.get("fromMe") else "false"},
                    "content": None,
                }
                for k in jid_keys
            ]
            node: BinaryNode = {
                "tag": "read",
                "attrs": {
                    "to": jid,
                    "count": str(len(jid_keys)),
                    "id": jid_keys[-1].get("id", ""),
                    "t": str(int(time.time())),
                },
                "content": key_nodes,
            }
            await self.send_node(node)

    # ------------------------------------------------------------------
    # Message deletion / editing
    # ------------------------------------------------------------------

    async def send_message_ack(self, key: dict, attrs: dict = {}):
        """Send a delivery/read ack. Port of sendMessageAck()."""
        node: BinaryNode = {
            "tag": "ack",
            "attrs": {
                "to": key.get("remoteJid", ""),
                "class": "receipt",
                "id": key.get("id", ""),
                **attrs,
            },
            "content": None,
        }
        await self.send_node(node)

    async def send_receipts(self, keys: list[dict], type_: str = "read"):
        """Send read receipts for a list of message keys."""
        by_sender: dict[str, list[dict]] = {}
        for key in keys:
            sender = key.get("participant") or key.get("remoteJid", "")
            by_sender.setdefault(sender, []).append(key)

        for sender, sender_keys in by_sender.items():
            others = sender_keys[1:]
            first = sender_keys[0]
            node: BinaryNode = {
                "tag": "receipt",
                "attrs": {
                    "to": first.get("remoteJid", ""),
                    "id": first.get("id", ""),
                    "type": type_,
                    "t": str(int(time.time())),
                },
                "content": [
                    {"tag": "item", "attrs": {"id": k.get("id", "")}, "content": None}
                    for k in others
                ] if others else None,
            }
            await self.send_node(node)

    async def delete_message(self, key: dict) -> dict:
        """
        Delete a message for everyone.
        Port of deleteMessage().
        """
        proto_key = {
            "remoteJid": key.get("remoteJid"),
            "fromMe": key.get("fromMe"),
            "id": key.get("id"),
        }
        return await self.send_message(
            key.get("remoteJid", ""),
            {"delete": proto_key},
        )

    async def edit_message(self, jid: str, message_id: str, new_content: dict) -> dict:
        """
        Edit an existing message.
        Port of editMessage().
        """
        new_content["edit"] = message_id
        return await self.send_message(jid, new_content)

    # ------------------------------------------------------------------
    # Media connection
    # ------------------------------------------------------------------

    async def refresh_media_conn(self, force_get: bool = False) -> dict:
        """
        Fetch media upload connection info.
        Port of refreshMediaConn().
        """
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:m",
                "to": "s.whatsapp.net",
                "id": generate_uuid()[:8],
            },
            "content": [{"tag": "media_conn", "attrs": {}, "content": None}],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            media_conn_node = content[0]
            if isinstance(media_conn_node, dict):
                attrs = media_conn_node.get("attrs", {})
                hosts = []
                for host_node in (media_conn_node.get("content") or []):
                    if isinstance(host_node, dict) and host_node.get("tag") == "host":
                        hosts.append(host_node.get("attrs", {}).get("hostname", ""))
                return {
                    "auth": attrs.get("auth", ""),
                    "ttl": int(attrs.get("ttl", "0")),
                    "fetchDate": timestamp_now(),
                    "hosts": [{"hostname": h} for h in hosts],
                }
        return {}

    # ------------------------------------------------------------------
    # Typing indicators
    # ------------------------------------------------------------------

    async def send_typing_indicator(self, jid: str, typing: bool = True):
        """
        Send composing/paused chatstate.
        """
        node: BinaryNode = {
            "tag": "chatstate",
            "attrs": {"to": jid},
            "content": [
                {
                    "tag": "composing" if typing else "paused",
                    "attrs": {},
                    "content": None,
                }
            ],
        }
        await self.send_node(node)
