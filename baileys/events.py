"""
Typed async event emitter.
Port of the Baileys EventEmitter pattern from src/Types/Events.ts
"""

from __future__ import annotations
import asyncio
import logging
from collections import defaultdict
from typing import Any, Callable, Coroutine

logger = logging.getLogger("baileys.events")


class BaileysEventEmitter:
    """
    Async event emitter. Mirrors the TypeScript EventEmitter used in Baileys.

    Events:
      connection.update       - ConnectionState changes
      creds.update            - Auth credential updates
      messages.upsert         - New/updated messages
      messages.update         - Message status updates
      messages.delete         - Deleted messages
      messages.reaction       - Message reactions
      message-receipt.update  - Delivery/read receipts
      messages.media-update   - Media updates
      presence.update         - Presence / typing status
      chats.upsert            - New/updated chats
      chats.update            - Chat property updates
      chats.phoneNumberShare  - Phone number sharing in chat
      chats.delete            - Deleted chats
      contacts.upsert         - New/updated contacts
      contacts.update         - Contact property updates
      groups.upsert           - New group metadata
      groups.update           - Group metadata updates
      group-participants.update - Group membership changes
      blocklist.set           - Full blocklist set
      blocklist.update        - Blocklist changes
      call                    - Incoming call events
      labels.edit             - Label edits
      labels.association      - Label associations
    """

    def __init__(self):
        self._listeners: dict[str, list[Callable]] = defaultdict(list)
        self._once_listeners: dict[str, list[Callable]] = defaultdict(list)

    def on(self, event: str, listener: Callable = None):
        """Register a persistent listener. Works as a direct call or decorator."""
        if listener is None:
            def decorator(fn: Callable) -> Callable:
                self._listeners[event].append(fn)
                return fn
            return decorator
        self._listeners[event].append(listener)
        return listener

    def once(self, event: str, listener: Callable = None):
        """Register a one-time listener. Works as a direct call or decorator."""
        if listener is None:
            def decorator(fn: Callable) -> Callable:
                self._once_listeners[event].append(fn)
                return fn
            return decorator
        self._once_listeners[event].append(listener)
        return listener

    def off(self, event: str, listener: Callable):
        """Remove a listener."""
        if listener in self._listeners[event]:
            self._listeners[event].remove(listener)
        if listener in self._once_listeners[event]:
            self._once_listeners[event].remove(listener)

    def remove_all_listeners(self, event: str | None = None):
        if event:
            self._listeners[event].clear()
            self._once_listeners[event].clear()
        else:
            self._listeners.clear()
            self._once_listeners.clear()

    async def emit(self, event: str, *args, **kwargs):
        """Emit an event, calling all registered async/sync listeners."""
        listeners = list(self._listeners.get(event, []))
        once_listeners = list(self._once_listeners.pop(event, []))

        for listener in listeners + once_listeners:
            try:
                result = listener(*args, **kwargs)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("Error in event listener for '%s'", event)

    def emit_sync(self, event: str, *args, **kwargs):
        """Schedule an emit on the current event loop."""
        loop = asyncio.get_event_loop()
        loop.create_task(self.emit(event, *args, **kwargs))

    # ------------------------------------------------------------------
    # Buffer support (port of event-buffer.ts)
    # ------------------------------------------------------------------

    def process(self, handler: Callable[[dict[str, Any]], None]):
        """
        Wrap the emitter with a buffering handler.
        Port of makeEventBuffer() - collect all events emitted during
        a sync operation and flush at the end.
        """
        return _BufferedEmitter(self, handler)


class _BufferedEmitter:
    """Collects events and flushes them as a batch."""

    def __init__(self, base: BaileysEventEmitter, flush_handler: Callable):
        self._base = base
        self._flush_handler = flush_handler
        self._buffer: dict[str, list] = defaultdict(list)

    def emit(self, event: str, data: Any):
        self._buffer[event].append(data)

    async def flush(self):
        buffered = dict(self._buffer)
        self._buffer.clear()
        await self._flush_handler(buffered)
