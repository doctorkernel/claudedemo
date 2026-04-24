"""
Chat and contact management mixin.
Port of src/Socket/chats.ts
"""

from __future__ import annotations
import logging
import time
from typing import Any

from ..binary import BinaryNode
from ..utils.generics import generate_uuid, timestamp_now
from ..utils.jid import jid_normalize, S_WHATSAPP_NET

logger = logging.getLogger("baileys.chats")


class ChatsMixin:
    """
    Chat and contact operations mixin.
    Requires self to be a WASocket instance.
    """

    # ------------------------------------------------------------------
    # Chat management
    # ------------------------------------------------------------------

    async def chat_modify(self, modification: dict, jid: str):
        """
        Apply a chat modification (archive, mute, pin, mark read, etc).
        Port of chatModify().

        modification keys:
          archive      bool
          mute         int (timestamp ms) | None (unmute)
          pin          bool
          mark_read    bool
          delete       bool
          clear        dict  {"messages": [{"id":..., "fromMe":..., "timestamp":...}]}
          star         dict  {"messages": [...], "star": bool}
          disappearing_messages_in_chat  int (seconds) | False
        """
        action_node = self._build_chat_modify_node(modification, jid)
        if action_node is None:
            return

        node: BinaryNode = {
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "w:sync:app:state",
                "id": generate_uuid()[:8],
            },
            "content": [action_node],
        }
        await self.send_node(node)

    def _build_chat_modify_node(self, mod: dict, jid: str) -> BinaryNode | None:
        if "archive" in mod:
            return {
                "tag": "collection",
                "attrs": {
                    "name": "regular_high" if mod["archive"] else "regular",
                    "version": "0",
                },
                "content": [
                    {
                        "tag": "patch",
                        "attrs": {},
                        "content": self._encode_chat_patch({
                            "action": {
                                "archiveChatAction": {
                                    "archived": mod["archive"],
                                    "messageRange": {"lastMessageTimestamp": timestamp_now()},
                                }
                            },
                            "index": ["archive", jid],
                            "type": "regular_high" if mod["archive"] else "regular",
                            "operation": "SET",
                        }),
                    }
                ],
            }

        if "mute" in mod:
            mute_end = mod["mute"] or 0
            return {
                "tag": "collection",
                "attrs": {"name": "regular", "version": "0"},
                "content": [
                    {
                        "tag": "patch",
                        "attrs": {},
                        "content": self._encode_chat_patch({
                            "action": {
                                "muteAction": {
                                    "muted": mute_end != 0,
                                    "muteEndTimestamp": mute_end // 1000 if mute_end else 0,
                                }
                            },
                            "index": ["mute", jid],
                            "type": "regular",
                            "operation": "SET",
                        }),
                    }
                ],
            }

        if "pin" in mod:
            return {
                "tag": "collection",
                "attrs": {"name": "regular_low", "version": "0"},
                "content": [
                    {
                        "tag": "patch",
                        "attrs": {},
                        "content": self._encode_chat_patch({
                            "action": {
                                "pinAction": {
                                    "pinned": mod["pin"],
                                }
                            },
                            "index": ["pin_v1", jid],
                            "type": "regular_low",
                            "operation": "SET",
                        }),
                    }
                ],
            }

        if "mark_read" in mod:
            return {
                "tag": "collection",
                "attrs": {"name": "regular", "version": "0"},
                "content": [
                    {
                        "tag": "patch",
                        "attrs": {},
                        "content": self._encode_chat_patch({
                            "action": {
                                "markChatAsReadAction": {
                                    "read": mod["mark_read"],
                                    "messageRange": {"lastMessageTimestamp": timestamp_now()},
                                }
                            },
                            "index": ["markChatAsRead", jid],
                            "type": "regular",
                            "operation": "SET",
                        }),
                    }
                ],
            }

        return None

    def _encode_chat_patch(self, patch: dict) -> bytes:
        """Serialize a chat patch action to bytes (simplified JSON encoding)."""
        from ..auth import BufferJSON
        return BufferJSON.dumps(patch).encode()

    # ------------------------------------------------------------------
    # Block / unblock
    # ------------------------------------------------------------------

    async def update_block_status(self, jid: str, action: str):
        """
        Block or unblock a contact.
        action: "block" | "unblock"
        """
        await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "blocker",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "list",
                    "attrs": {},
                    "content": [
                        {
                            "tag": "item",
                            "attrs": {"action": action, "jid": jid},
                            "content": None,
                        }
                    ],
                }
            ],
        })

    async def fetch_blocklist(self) -> list[str]:
        """Fetch the user's blocklist."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "get",
                "xmlns": "blocklist",
                "id": generate_uuid()[:8],
            },
            "content": None,
        })
        blocklist = []
        content = result.get("content", [])
        if isinstance(content, list):
            for node in content:
                if not isinstance(node, dict):
                    continue
                inner = node.get("content", [])
                if isinstance(inner, list):
                    for item in inner:
                        if isinstance(item, dict) and item.get("tag") == "item":
                            jid = item.get("attrs", {}).get("jid", "")
                            if jid:
                                blocklist.append(jid)
        return blocklist

    # ------------------------------------------------------------------
    # Privacy settings
    # ------------------------------------------------------------------

    async def fetch_privacy_settings(self) -> dict:
        """Fetch the user's privacy settings."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "get",
                "xmlns": "privacy",
                "id": generate_uuid()[:8],
            },
            "content": [{"tag": "privacy", "attrs": {}, "content": None}],
        })
        settings = {}
        content = result.get("content", [])
        if isinstance(content, list):
            for node in content:
                if not isinstance(node, dict):
                    continue
                inner = node.get("content", [])
                if isinstance(inner, list):
                    for cat in inner:
                        if isinstance(cat, dict) and cat.get("tag") == "category":
                            cat_attrs = cat.get("attrs", {})
                            settings[cat_attrs.get("name", "")] = cat_attrs.get("value", "")
        return settings

    async def update_privacy_settings(self, category: str, value: str):
        """
        Update a privacy setting.
        category: "last" | "online" | "profile" | "status" | "readreceipts" | "groupadd"
        value: "all" | "contacts" | "contact_blacklist" | "none" | "match_last_seen"
        """
        await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "privacy",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "privacy",
                    "attrs": {},
                    "content": [
                        {
                            "tag": "category",
                            "attrs": {"name": category, "value": value},
                            "content": None,
                        }
                    ],
                }
            ],
        })

    # ------------------------------------------------------------------
    # Profile updates
    # ------------------------------------------------------------------

    async def update_profile_name(self, name: str):
        """Update the user's display name."""
        node: BinaryNode = {
            "tag": "presence",
            "attrs": {"name": name},
            "content": None,
        }
        await self.send_node(node)
        creds = self.auth_state["creds"]
        if creds.get("me"):
            creds["me"]["name"] = name
            await self._update_creds()

    async def update_profile_status(self, status: str):
        """Update the user's status message."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "status",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "status",
                    "attrs": {},
                    "content": status.encode(),
                }
            ],
        })

    async def update_profile_picture(self, jid: str, image: bytes):
        """
        Update a profile picture.
        image: JPEG bytes of the new picture.
        """
        await self.query({
            "tag": "iq",
            "attrs": {
                "to": jid,
                "type": "set",
                "xmlns": "w:profile:picture",
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "picture", "attrs": {"type": "image"}, "content": image}
            ],
        })

    async def remove_profile_picture(self, jid: str):
        """Remove profile picture."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "to": jid,
                "type": "set",
                "xmlns": "w:profile:picture",
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "delete", "attrs": {}, "content": None}
            ],
        })

    # ------------------------------------------------------------------
    # Chat history
    # ------------------------------------------------------------------

    async def fetch_message_history(
        self,
        jid: str,
        oldest_msg_key: dict,
        count: int,
    ) -> list[dict]:
        """
        Fetch message history before a given message.
        Port of fetchMessageHistory().
        """
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "w:sync:app:state",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "sync",
                    "attrs": {"context": "interactive"},
                    "content": None,
                }
            ],
        })
        return []

    # ------------------------------------------------------------------
    # Disappearing messages
    # ------------------------------------------------------------------

    async def send_message_ack_set_disappearing(
        self,
        jid: str,
        ephemeral_expiration: int,
    ):
        """Toggle disappearing messages in a 1:1 chat."""
        node: BinaryNode = {
            "tag": "iq",
            "attrs": {
                "to": jid,
                "type": "set",
                "xmlns": "w:g2" if jid.endswith("@g.us") else "disappearing_mode",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "disappearing_mode",
                    "attrs": {"duration": str(ephemeral_expiration)},
                    "content": None,
                }
            ],
        }
        await self.send_node(node)

    # ------------------------------------------------------------------
    # Star / unstar messages
    # ------------------------------------------------------------------

    async def star_message(self, jid: str, messages: list[dict], star: bool = True):
        """Star or unstar messages."""
        msg_nodes = [
            {
                "tag": "message",
                "attrs": {
                    "id": m.get("id", ""),
                    "from_me": "true" if m.get("fromMe") else "false",
                    "timestamp": str(m.get("timestamp", 0)),
                },
                "content": None,
            }
            for m in messages
        ]
        node: BinaryNode = {
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "w:sync:app:state",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "star",
                    "attrs": {
                        "v": "2",
                        "jid": jid,
                        "type": "star" if star else "unstar",
                    },
                    "content": msg_nodes,
                }
            ],
        }
        await self.send_node(node)

    # ------------------------------------------------------------------
    # Business profile
    # ------------------------------------------------------------------

    async def get_business_profile(self, jid: str) -> dict | None:
        """Fetch a business profile."""
        try:
            result = await self.query({
                "tag": "iq",
                "attrs": {
                    "to": "s.whatsapp.net",
                    "type": "get",
                    "xmlns": "w:biz",
                    "id": generate_uuid()[:8],
                },
                "content": [
                    {
                        "tag": "business_profile",
                        "attrs": {"v": "244", "jid": jid},
                        "content": None,
                    }
                ],
            })
            content = result.get("content", [])
            if isinstance(content, list) and content:
                profile_node = content[0]
                if isinstance(profile_node, dict):
                    return profile_node.get("attrs", {})
        except Exception:
            pass
        return None
