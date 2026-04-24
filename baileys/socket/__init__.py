from .base import WASocket
from .messages_send import MessagesSendMixin
from .messages_recv import MessagesRecvMixin
from .groups import GroupsMixin
from .chats import ChatsMixin


class WAFullSocket(
    MessagesSendMixin,
    MessagesRecvMixin,
    GroupsMixin,
    ChatsMixin,
    WASocket,
):
    """
    Full-featured WhatsApp socket combining all mixins.
    Equivalent to makeWASocket() in Baileys.
    """
    pass


__all__ = ["WASocket", "WAFullSocket"]
