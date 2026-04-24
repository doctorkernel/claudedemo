"""
In-memory store for chats, messages, contacts, and presence.
Port of src/Store/make-in-memory-store.ts
"""

from __future__ import annotations
import logging
from collections import defaultdict
from typing import Any, Callable

from .utils.jid import jid_normalize
from .utils.messages import get_content_type, extract_message_content

logger = logging.getLogger("baileys.store")


class WAMessageStore(dict):
    """Dict subclass storing messages keyed by ID."""

    def upsert(self, messages: list[dict], type_: str = "append"):
        for msg in messages:
            key = msg.get("key", {})
            msg_id = key.get("id", "")
            if type_ == "notify" or msg_id not in self:
                self[msg_id] = msg
            else:
                self[msg_id].update(msg)

    def get_message(self, msg_id: str) -> dict | None:
        return self.get(msg_id)

    def to_json(self) -> list:
        return list(self.values())


class InMemoryStore:
    """
    Full in-memory store. Port of makeInMemoryStore().

    Tracks: chats, messages, contacts, presence, groupMetadata.
    Binds to a socket's event emitter to stay in sync.
    """

    def __init__(self):
        self.chats: dict[str, dict] = {}
        self.messages: dict[str, WAMessageStore] = defaultdict(WAMessageStore)
        self.contacts: dict[str, dict] = {}
        self.presence: dict[str, dict] = {}
        self.group_metadata: dict[str, dict] = {}

    def bind(self, ev: Any):
        """Bind to a BaileysEventEmitter to keep the store in sync."""
        ev.on("connection.update", self._handle_connection_update)
        ev.on("chats.upsert", self._handle_chats_upsert)
        ev.on("chats.update", self._handle_chats_update)
        ev.on("chats.delete", self._handle_chats_delete)
        ev.on("contacts.upsert", self._handle_contacts_upsert)
        ev.on("contacts.update", self._handle_contacts_update)
        ev.on("messages.upsert", self._handle_messages_upsert)
        ev.on("messages.update", self._handle_messages_update)
        ev.on("messages.delete", self._handle_messages_delete)
        ev.on("presence.update", self._handle_presence_update)
        ev.on("groups.upsert", self._handle_groups_upsert)
        ev.on("groups.update", self._handle_groups_update)

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    def _handle_connection_update(self, update: dict):
        pass  # Could track isOnline etc.

    def _handle_chats_upsert(self, chats: list[dict]):
        for chat in chats:
            jid = chat.get("id", "")
            if jid in self.chats:
                self.chats[jid].update(chat)
            else:
                self.chats[jid] = chat

    def _handle_chats_update(self, updates: list[dict]):
        for update in updates:
            jid = update.get("id", "")
            if jid in self.chats:
                self.chats[jid].update(update)

    def _handle_chats_delete(self, jids: list[str]):
        for jid in jids:
            self.chats.pop(jid, None)
            self.messages.pop(jid, None)

    def _handle_contacts_upsert(self, contacts: list[dict]):
        for c in contacts:
            cid = c.get("id", "")
            if cid:
                self.contacts[cid] = {**self.contacts.get(cid, {}), **c}

    def _handle_contacts_update(self, updates: list[dict]):
        for update in updates:
            cid = update.get("id", "")
            if cid in self.contacts:
                self.contacts[cid].update(update)

    def _handle_messages_upsert(self, payload: dict):
        msgs = payload.get("messages", [])
        type_ = payload.get("type", "append")
        for msg in msgs:
            jid = jid_normalize(msg.get("key", {}).get("remoteJid", ""))
            if jid:
                self.messages[jid].upsert([msg], type_)

    def _handle_messages_update(self, updates: list[dict]):
        for update in updates:
            key = update.get("key", {})
            jid = jid_normalize(key.get("remoteJid", ""))
            msg_id = key.get("id", "")
            if jid and msg_id and msg_id in self.messages[jid]:
                self.messages[jid][msg_id].update(update)

    def _handle_messages_delete(self, item: dict):
        if "keys" in item:
            for key in item["keys"]:
                jid = jid_normalize(key.get("remoteJid", ""))
                msg_id = key.get("id", "")
                if jid and msg_id:
                    self.messages[jid].pop(msg_id, None)
        elif "jid" in item:
            jid = jid_normalize(item["jid"])
            self.messages.pop(jid, None)

    def _handle_presence_update(self, payload: dict):
        jid = payload.get("id", "")
        presences = payload.get("presences", {})
        if jid:
            self.presence.setdefault(jid, {}).update(presences)

    def _handle_groups_upsert(self, groups: list[dict]):
        for g in groups:
            gid = g.get("id", "")
            if gid:
                self.group_metadata[gid] = g

    def _handle_groups_update(self, updates: list[dict]):
        for update in updates:
            gid = update.get("id", "")
            if gid in self.group_metadata:
                self.group_metadata[gid].update(update)

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------

    def get_message(self, jid: str, msg_id: str) -> dict | None:
        jid = jid_normalize(jid)
        return self.messages.get(jid, {}).get(msg_id)

    def most_recent_message(self, jid: str) -> dict | None:
        jid = jid_normalize(jid)
        msgs = list(self.messages.get(jid, {}).values())
        if not msgs:
            return None
        return max(msgs, key=lambda m: m.get("messageTimestamp", 0))

    def load_messages(self, jid: str, count: int, before: dict | None = None) -> list[dict]:
        jid = jid_normalize(jid)
        msgs = sorted(
            self.messages.get(jid, {}).values(),
            key=lambda m: m.get("messageTimestamp", 0),
            reverse=True,
        )
        if before:
            before_ts = before.get("messageTimestamp", float("inf"))
            msgs = [m for m in msgs if m.get("messageTimestamp", 0) < before_ts]
        return list(reversed(msgs[:count]))

    def write_to_file(self, path: str):
        """Persist store to a JSON file."""
        import json
        from .auth import BufferJSON
        data = {
            "chats": list(self.chats.values()),
            "messages": {
                jid: store.to_json()
                for jid, store in self.messages.items()
            },
            "contacts": list(self.contacts.values()),
        }
        with open(path, "w") as f:
            f.write(BufferJSON.dumps(data))

    def read_from_file(self, path: str):
        """Load store from a JSON file."""
        import json
        import os
        from .auth import BufferJSON
        if not os.path.exists(path):
            return
        with open(path, "r") as f:
            data = BufferJSON.loads(f.read())
        for chat in data.get("chats", []):
            self.chats[chat["id"]] = chat
        for jid, msgs in data.get("messages", {}).items():
            for msg in msgs:
                self.messages[jid][msg["key"]["id"]] = msg
        for contact in data.get("contacts", []):
            self.contacts[contact["id"]] = contact


def make_in_memory_store() -> InMemoryStore:
    """Factory function. Port of makeInMemoryStore()."""
    return InMemoryStore()
