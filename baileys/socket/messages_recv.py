"""
Message receiving and processing mixin.
Port of src/Socket/messages-recv.ts
"""

from __future__ import annotations
import asyncio
import logging
import time
from typing import Any

from ..binary import BinaryNode, get_binary_node_child, get_binary_node_children
from ..utils.generics import timestamp_now, to_number
from ..utils.jid import jid_normalize, is_jid_group, is_jid_status_broadcast
from ..utils.messages import get_content_type, extract_message_content

logger = logging.getLogger("baileys.recv")


class MessagesRecvMixin:
    """
    Mixin for processing incoming messages, receipts, and notifications.
    """

    async def _handle_message(self, node: BinaryNode):
        """
        Process an incoming <message> node.
        Port of processMessage() / handleMessage().
        """
        attrs = node.get("attrs", {})
        jid = attrs.get("from", "")
        msg_type = attrs.get("type", "text")
        participant = attrs.get("participant")
        notify = attrs.get("notify")
        msg_id = attrs.get("id", "")
        timestamp = int(attrs.get("t", time.time()))

        if not jid or not msg_id:
            return

        # Parse the enc/content nodes
        message = await self._decrypt_message(node)

        if message is None:
            logger.debug("Could not decrypt message %s from %s", msg_id, jid)
            return

        key = {
            "remoteJid": jid,
            "fromMe": False,
            "id": msg_id,
        }
        if participant:
            key["participant"] = participant

        wa_msg = {
            "key": key,
            "message": message,
            "messageTimestamp": timestamp,
            "pushName": notify,
            "status": 2,  # DELIVERY_ACK
        }

        # Send delivery receipt
        asyncio.create_task(self._send_delivery_receipt(key))

        # Emit messages.upsert
        await self.ev.emit("messages.upsert", {
            "messages": [wa_msg],
            "type": "notify",
        })

    async def _decrypt_message(self, node: BinaryNode) -> dict | None:
        """
        Attempt to decrypt an encrypted message node.
        Returns the decrypted WAMessage content dict or None.
        """
        content = node.get("content")
        if not isinstance(content, list):
            return None

        # Find enc nodes
        enc_nodes = [c for c in content if isinstance(c, dict) and c.get("tag") == "enc"]
        if not enc_nodes:
            # Might be a plaintext protocol message
            return self._parse_plaintext_message(node)

        for enc_node in enc_nodes:
            enc_content = enc_node.get("content")
            enc_type = enc_node.get("attrs", {}).get("type", "")
            if not isinstance(enc_content, bytes):
                continue

            try:
                decrypted = await self._decrypt_enc_node(enc_content, enc_type, node)
                if decrypted:
                    return decrypted
            except Exception as e:
                logger.warning("Decryption failed for enc type %s: %s", enc_type, e)

        return None

    async def _decrypt_enc_node(self, ciphertext: bytes, enc_type: str, node: BinaryNode) -> dict | None:
        """Decrypt a single enc node. Stub — full Signal decryption requires sessions."""
        from ..auth import BufferJSON
        from ..crypto.core import unpad_random_max16
        try:
            # In a full implementation: use Signal Protocol to decrypt
            # For now, attempt a JSON parse (works if sender used simplified encoding)
            unpadded = unpad_random_max16(ciphertext)
            decoded = BufferJSON.loads(unpadded.decode("utf-8"))
            return decoded
        except Exception:
            pass
        return None

    def _parse_plaintext_message(self, node: BinaryNode) -> dict | None:
        """Parse non-encrypted protocol messages (server notices, etc.)."""
        return None

    async def _send_delivery_receipt(self, key: dict):
        """Send a delivery receipt for a received message."""
        jid = key.get("remoteJid", "")
        msg_id = key.get("id", "")
        participant = key.get("participant")

        attrs = {
            "to": jid,
            "id": msg_id,
            "t": str(int(time.time())),
        }
        if participant:
            attrs["participant"] = participant

        node: BinaryNode = {
            "tag": "receipt",
            "attrs": attrs,
            "content": None,
        }
        try:
            await self.send_node(node)
        except Exception:
            pass

    async def _handle_receipt(self, node: BinaryNode):
        """
        Process a <receipt> node (delivery/read acknowledgment).
        Port of handleReceipt().
        """
        attrs = node.get("attrs", {})
        jid = attrs.get("from", "")
        receipt_type = attrs.get("type", "delivery")
        msg_id = attrs.get("id", "")
        participant = attrs.get("participant")
        timestamp = int(attrs.get("t", time.time()))

        if not jid or not msg_id:
            return

        key = {
            "remoteJid": jid,
            "fromMe": True,
            "id": msg_id,
        }
        if participant:
            key["participant"] = participant

        # Collect all IDs (main + items)
        ids = [msg_id]
        content = node.get("content", [])
        if isinstance(content, list):
            for child in content:
                if isinstance(child, dict) and child.get("tag") == "item":
                    item_id = child.get("attrs", {}).get("id")
                    if item_id:
                        ids.append(item_id)

        updates = []
        for id_ in ids:
            update_key = {**key, "id": id_}
            if receipt_type == "read" or receipt_type == "read-self":
                updates.append({"key": update_key, "update": {"status": 4}})  # READ
            elif receipt_type == "inactive" or receipt_type == "":
                updates.append({"key": update_key, "update": {"status": 3}})  # DELIVERY_ACK
            elif receipt_type == "played":
                updates.append({"key": update_key, "update": {"status": 5}})  # PLAYED

        if updates:
            await self.ev.emit("messages.update", updates)

        # ACK the receipt
        ack_node: BinaryNode = {
            "tag": "ack",
            "attrs": {
                "to": jid,
                "class": "receipt",
                "id": msg_id,
                "type": receipt_type,
            },
            "content": None,
        }
        try:
            await self.send_node(ack_node)
        except Exception:
            pass

    async def _handle_notification(self, node: BinaryNode):
        """
        Process a <notification> node.
        Handles group events, account changes, etc.
        """
        attrs = node.get("attrs", {})
        jid = attrs.get("from", "")
        notify_type = attrs.get("type", "")
        msg_id = attrs.get("id", "")
        participant = attrs.get("participant")
        timestamp = int(attrs.get("t", time.time()))

        if notify_type == "w:gp2":
            await self._handle_group_notification(node, jid, participant, timestamp)
        elif notify_type == "picture":
            await self._handle_picture_notification(node, jid)
        elif notify_type == "status":
            await self._handle_status_notification(node, jid)
        elif notify_type == "account_sync":
            await self._handle_account_sync(node)

        # ACK the notification
        ack_node: BinaryNode = {
            "tag": "ack",
            "attrs": {
                "to": jid,
                "class": "notification",
                "id": msg_id,
                "type": notify_type,
            },
            "content": None,
        }
        try:
            await self.send_node(ack_node)
        except Exception:
            pass

    async def _handle_group_notification(
        self,
        node: BinaryNode,
        jid: str,
        participant: str | None,
        timestamp: int,
    ):
        """Process group membership/settings changes."""
        content = node.get("content", [])
        if not isinstance(content, list):
            return

        for child in content:
            if not isinstance(child, dict):
                continue
            child_tag = child.get("tag", "")
            child_attrs = child.get("attrs", {})

            if child_tag in ("add", "remove", "promote", "demote"):
                participants = [
                    c.get("attrs", {}).get("jid", "")
                    for c in (child.get("content") or [])
                    if isinstance(c, dict) and c.get("tag") == "participant"
                ]
                await self.ev.emit("group-participants.update", {
                    "id": jid,
                    "participants": participants,
                    "action": child_tag,
                })
            elif child_tag == "subject":
                await self.ev.emit("groups.update", [{
                    "id": jid,
                    "subject": child_attrs.get("subject", ""),
                    "subjectTime": timestamp,
                    "subjectOwner": participant,
                }])
            elif child_tag == "description":
                desc_content = child.get("content")
                desc = ""
                if isinstance(desc_content, list):
                    for item in desc_content:
                        if isinstance(item, dict) and item.get("tag") == "body":
                            body = item.get("content")
                            if isinstance(body, bytes):
                                desc = body.decode()
                            elif isinstance(body, str):
                                desc = body
                await self.ev.emit("groups.update", [{
                    "id": jid,
                    "desc": desc,
                    "descId": child_attrs.get("id"),
                    "descOwner": participant,
                }])
            elif child_tag == "announce":
                await self.ev.emit("groups.update", [{
                    "id": jid,
                    "announce": child_attrs.get("v") == "true",
                }])
            elif child_tag == "restrict":
                await self.ev.emit("groups.update", [{
                    "id": jid,
                    "restrict": child_attrs.get("v") == "true",
                }])

    async def _handle_picture_notification(self, node: BinaryNode, jid: str):
        await self.ev.emit("contacts.update", [{"id": jid, "imgUrl": "changed"}])

    async def _handle_status_notification(self, node: BinaryNode, jid: str):
        content = node.get("content", [])
        if isinstance(content, list) and content:
            first = content[0]
            if isinstance(first, dict):
                status = first.get("content")
                if isinstance(status, bytes):
                    status = status.decode()
                await self.ev.emit("contacts.update", [{"id": jid, "status": status}])

    async def _handle_account_sync(self, node: BinaryNode):
        """Handle account sync notifications."""
        pass
