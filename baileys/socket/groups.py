"""
Group management mixin.
Port of src/Socket/groups.ts
"""

from __future__ import annotations
import logging
from typing import Any

from ..binary import BinaryNode, get_binary_node_child, get_binary_node_children
from ..utils.generics import generate_uuid

logger = logging.getLogger("baileys.groups")


class GroupsMixin:
    """
    Group operations mixin.
    Requires self to be a WASocket instance.
    """

    async def group_metadata(self, jid: str) -> dict:
        """
        Fetch group metadata (participants, subject, desc, etc).
        Port of groupMetadata().
        """
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "get",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "query",
                    "attrs": {"request": "interactive"},
                    "content": None,
                }
            ],
        })
        return self._parse_group_metadata(result, jid)

    def _parse_group_metadata(self, node: BinaryNode, jid: str) -> dict:
        content = node.get("content", [])
        if not isinstance(content, list):
            return {"id": jid, "participants": []}

        group_node = next(
            (c for c in content if isinstance(c, dict) and c.get("tag") == "group"),
            None,
        )
        if not group_node:
            return {"id": jid, "participants": []}

        attrs = group_node.get("attrs", {})
        group_content = group_node.get("content", [])

        participants = []
        desc = None
        desc_id = None

        if isinstance(group_content, list):
            for item in group_content:
                if not isinstance(item, dict):
                    continue
                tag = item.get("tag", "")
                item_attrs = item.get("attrs", {})

                if tag == "participant":
                    participants.append({
                        "id": item_attrs.get("jid", ""),
                        "admin": item_attrs.get("type"),  # "admin" | "superadmin" | None
                    })
                elif tag == "description":
                    desc_id = item_attrs.get("id")
                    for child in (item.get("content") or []):
                        if isinstance(child, dict) and child.get("tag") == "body":
                            body = child.get("content")
                            if isinstance(body, bytes):
                                desc = body.decode()
                            elif isinstance(body, str):
                                desc = body

        return {
            "id": jid,
            "owner": attrs.get("creator"),
            "subject": attrs.get("subject", ""),
            "subjectTime": int(attrs.get("s_t", "0") or "0"),
            "creation": int(attrs.get("creation", "0") or "0"),
            "desc": desc,
            "descId": desc_id,
            "restrict": attrs.get("restrict") == "1",
            "announce": attrs.get("announce") == "1",
            "joinApprovalMode": attrs.get("join_approval_mode") == "1",
            "memberAddMode": attrs.get("member_add_mode"),
            "participants": participants,
            "ephemeralDuration": int(attrs.get("ephemeral", "0") or "0") or None,
        }

    async def group_create(self, subject: str, participants: list[str]) -> dict:
        """
        Create a new group.
        Port of groupCreate().
        """
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": "@g.us",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "create",
                    "attrs": {
                        "subject": subject,
                        "key": generate_uuid()[:8],
                    },
                    "content": [
                        {
                            "tag": "participant",
                            "attrs": {"jid": p},
                            "content": None,
                        }
                        for p in participants
                    ],
                }
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            group_node = content[0]
            if isinstance(group_node, dict):
                group_id = group_node.get("attrs", {}).get("jid", "")
                return await self.group_metadata(group_id) if group_id else {}
        return {}

    async def group_leave(self, jid: str):
        """Leave a group."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": "@g.us",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "leave",
                    "attrs": {},
                    "content": [
                        {"tag": "group", "attrs": {"id": jid}, "content": None}
                    ],
                }
            ],
        })

    async def group_update_subject(self, jid: str, subject: str):
        """Update group subject/name."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "subject", "attrs": {}, "content": subject.encode()}
            ],
        })

    async def group_update_description(self, jid: str, description: str | None = None):
        """Update or remove group description."""
        content_node = [
            {"tag": "body", "attrs": {}, "content": description.encode() if description else b""}
        ]
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "description",
                    "attrs": {"id": generate_uuid()[:8], "prev": "none"},
                    "content": content_node,
                }
            ],
        })

    async def group_participants_update(
        self,
        jid: str,
        participants: list[str],
        action: str,
    ) -> list[dict]:
        """
        Add, remove, promote, or demote participants.
        Port of groupParticipantsUpdate().

        action: "add" | "remove" | "promote" | "demote"
        """
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": action,
                    "attrs": {},
                    "content": [
                        {
                            "tag": "participant",
                            "attrs": {"jid": p},
                            "content": None,
                        }
                        for p in participants
                    ],
                }
            ],
        })
        outcomes = []
        content = result.get("content", [])
        if isinstance(content, list):
            for node in content:
                if not isinstance(node, dict):
                    continue
                inner = node.get("content", [])
                if isinstance(inner, list):
                    for p_node in inner:
                        if isinstance(p_node, dict) and p_node.get("tag") == "participant":
                            p_attrs = p_node.get("attrs", {})
                            outcomes.append({
                                "status": p_attrs.get("error", "200"),
                                "jid": p_attrs.get("jid", ""),
                                "content": p_node,
                            })
        return outcomes

    async def group_accept_invite(self, code: str) -> str | None:
        """Accept a group invite via link code."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": "@g.us",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "invite",
                    "attrs": {"code": code},
                    "content": None,
                }
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            group = content[0]
            if isinstance(group, dict):
                return group.get("attrs", {}).get("jid")
        return None

    async def group_invite_code(self, jid: str) -> str | None:
        """Fetch a group's invite code."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "get",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "invite", "attrs": {}, "content": None}
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            invite_node = content[0]
            if isinstance(invite_node, dict):
                return invite_node.get("attrs", {}).get("code")
        return None

    async def group_revoke_invite(self, jid: str) -> str | None:
        """Revoke and regenerate a group's invite code."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "invite", "attrs": {}, "content": None}
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            invite_node = content[0]
            if isinstance(invite_node, dict):
                return invite_node.get("attrs", {}).get("code")
        return None

    async def group_get_invite_info(self, code: str) -> dict:
        """Get info about a group from its invite code."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "get",
                "xmlns": "w:g2",
                "to": "@g.us",
                "id": generate_uuid()[:8],
            },
            "content": [
                {"tag": "invite", "attrs": {"code": code}, "content": None}
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            group_node = content[0]
            if isinstance(group_node, dict):
                return group_node.get("attrs", {})
        return {}

    async def group_update_setting(self, jid: str, setting: str, value: str | None = None):
        """
        Update group settings.
        setting: "announcement" | "locked" | "not_announcement" | "unlocked"
        """
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": setting,
                    "attrs": {"v": value} if value else {},
                    "content": None,
                }
            ],
        })

    async def group_toggle_ephemeral(self, jid: str, ephemeral_expiration: int):
        """
        Toggle disappearing messages in a group.
        ephemeral_expiration: 0 (off), 86400 (24h), 604800 (7d), 7776000 (90d)
        """
        content: list[BinaryNode] = []
        if ephemeral_expiration > 0:
            content = [
                {
                    "tag": "ephemeral",
                    "attrs": {"expiration": str(ephemeral_expiration)},
                    "content": None,
                }
            ]
        else:
            content = [
                {"tag": "not_ephemeral", "attrs": {}, "content": None}
            ]
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": content,
        })

    async def group_fetch_all_participating(self) -> dict[str, dict]:
        """Fetch metadata for all groups the user participates in."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "type": "get",
                "xmlns": "w:g2",
                "to": "@g.us",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "participating",
                    "attrs": {},
                    "content": [
                        {"tag": "participants", "attrs": {}, "content": None},
                        {"tag": "description", "attrs": {}, "content": None},
                    ],
                }
            ],
        })
        groups: dict[str, dict] = {}
        content = result.get("content", [])
        if isinstance(content, list):
            for node in content:
                if not isinstance(node, dict):
                    continue
                inner = node.get("content", [])
                if isinstance(inner, list):
                    for g_node in inner:
                        if isinstance(g_node, dict) and g_node.get("tag") == "group":
                            g_id = g_node.get("attrs", {}).get("jid", "")
                            if g_id:
                                groups[g_id] = self._parse_group_metadata(
                                    {"content": [g_node]}, g_id
                                )
        return groups

    async def group_approve_join_request(self, jid: str, participants: list[str]):
        """Approve pending join requests."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "membership_requests_action",
                    "attrs": {},
                    "content": [
                        {
                            "tag": "approve",
                            "attrs": {},
                            "content": [
                                {
                                    "tag": "participant",
                                    "attrs": {"jid": p},
                                    "content": None,
                                }
                                for p in participants
                            ],
                        }
                    ],
                }
            ],
        })

    async def group_reject_join_request(self, jid: str, participants: list[str]):
        """Reject pending join requests."""
        await self.query({
            "tag": "iq",
            "attrs": {
                "type": "set",
                "xmlns": "w:g2",
                "to": jid,
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "membership_requests_action",
                    "attrs": {},
                    "content": [
                        {
                            "tag": "reject",
                            "attrs": {},
                            "content": [
                                {
                                    "tag": "participant",
                                    "attrs": {"jid": p},
                                    "content": None,
                                }
                                for p in participants
                            ],
                        }
                    ],
                }
            ],
        })
