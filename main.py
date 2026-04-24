"""
Example usage of the Baileys Python port.
Mirrors the quickstart example from the Baileys README.
"""

import asyncio
import logging

from baileys import (
    make_wa_socket,
    use_multi_file_auth_state,
    make_in_memory_store,
    DisconnectReason,
    is_jid_group,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("main")


async def connect_to_whatsapp():
    # Persist auth credentials across restarts
    state, save_creds = await use_multi_file_auth_state("auth_info")

    # Create in-memory store to cache chats, messages, contacts
    store = make_in_memory_store()

    sock = make_wa_socket({
        "auth": state,
        "print_qr_in_terminal": True,   # Display QR in terminal
        "sync_full_history": False,
    })

    # Bind the store to the socket's event emitter
    store.bind(sock.ev)

    # ----------------------------------------------------------------
    # Save credentials whenever they update
    # ----------------------------------------------------------------
    @sock.ev.on("creds.update")
    async def on_creds_update(creds):
        await save_creds()

    # ----------------------------------------------------------------
    # Connection state changes
    # ----------------------------------------------------------------
    @sock.ev.on("connection.update")
    async def on_connection(update):
        connection = update.get("connection")
        qr = update.get("qr")
        last_disconnect = update.get("lastDisconnect")

        if qr:
            logger.info("QR code ready — scan with WhatsApp on your phone")

        if connection == "close":
            disconnect_error = last_disconnect.get("error") if last_disconnect else None
            status_code = (
                disconnect_error.get("status_code")
                if isinstance(disconnect_error, dict)
                else None
            )
            should_reconnect = status_code != DisconnectReason.LOGGED_OUT
            logger.info(
                "Connection closed (status: %s). Reconnect: %s",
                status_code,
                should_reconnect,
            )
            if should_reconnect:
                await asyncio.sleep(2)
                await connect_to_whatsapp()

        elif connection == "open":
            logger.info("Connection opened!")

    # ----------------------------------------------------------------
    # Incoming messages
    # ----------------------------------------------------------------
    @sock.ev.on("messages.upsert")
    async def on_messages(payload):
        messages = payload.get("messages", [])
        msg_type = payload.get("type")

        for msg in messages:
            if msg_type != "notify":
                continue

            key = msg.get("key", {})
            from_me = key.get("fromMe", False)
            jid = key.get("remoteJid", "")
            msg_id = key.get("id", "")
            message_content = msg.get("message", {})

            if from_me or not jid:
                continue

            # Get text content
            text = (
                message_content.get("conversation")
                or message_content.get("extendedTextMessage", {}).get("text", "")
                or ""
            )

            logger.info("New message from %s: %s", jid, text[:100])

            # Auto-reply to text messages
            if text.lower() == "hello":
                await sock.send_message(jid, {"text": "Hello! Bot is running."})

            # Echo back other messages
            elif text:
                await sock.send_message(
                    jid,
                    {"text": f"Echo: {text}"},
                    options={"quoted": msg},
                )

    # ----------------------------------------------------------------
    # Message status updates (read receipts, delivery)
    # ----------------------------------------------------------------
    @sock.ev.on("messages.update")
    async def on_messages_update(updates):
        for update in updates:
            key = update.get("key", {})
            status = update.get("update", {}).get("status")
            logger.debug("Message %s status -> %s", key.get("id"), status)

    # ----------------------------------------------------------------
    # Group events
    # ----------------------------------------------------------------
    @sock.ev.on("group-participants.update")
    async def on_group_update(update):
        jid = update.get("id")
        action = update.get("action")
        participants = update.get("participants", [])
        logger.info("Group %s: %s %s", jid, action, participants)

    # ----------------------------------------------------------------
    # Presence / typing
    # ----------------------------------------------------------------
    @sock.ev.on("presence.update")
    async def on_presence(update):
        jid = update.get("id")
        presences = update.get("presences", {})
        for participant, presence in presences.items():
            logger.debug("%s presence: %s", participant, presence.get("lastKnownPresence"))

    # ----------------------------------------------------------------
    # Chats
    # ----------------------------------------------------------------
    @sock.ev.on("chats.upsert")
    async def on_chats(chats):
        logger.info("Chats upserted: %d", len(chats))

    @sock.ev.on("contacts.upsert")
    async def on_contacts(contacts):
        logger.info("Contacts upserted: %d", len(contacts))

    # Start the connection
    await sock.connect()

    # Keep the event loop running
    while True:
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(connect_to_whatsapp())
