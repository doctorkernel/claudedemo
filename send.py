"""
send.py — Send a WhatsApp message using the Python Baileys port.
Mirrors doctorkernel/baileys-whatsapp-hello-world/send.js exactly.

Usage:
    python send.py <phone-number|group-jid|groups> [message] [options]

    python send.py 15551234567
    python send.py 15551234567 "Hello from Python"
    python send.py 15551234567 --image /path/to/photo.jpg --caption "Hello"
    python send.py 123456789012345678@g.us "Hello group"
    python send.py groups

Options:
    --image <path>       Path to an image file to send
    --caption <text>     Caption for the image (defaults to message text)
    --auth-path <dir>    Auth state directory (default: auth_info)

Environment variables:
    WHATSAPP_NUMBER
    WHATSAPP_MESSAGE
    WHATSAPP_IMAGE_PATH
    WHATSAPP_CAPTION
    WHATSAPP_AUTH_PATH
    WHATSAPP_DELIVERY_TIMEOUT_MS  (default: 15000)
    WHATSAPP_SUPPRESS_DECRYPT_WARNINGS  (default: 1)
"""

import asyncio
import logging
import os
import re
import sys

from baileys import (
    make_wa_socket,
    use_multi_file_auth_state,
    DisconnectReason,
)

# ---------------------------------------------------------------------------
# Suppress known Baileys decrypt noise (mirrors WHATSAPP_SUPPRESS_DECRYPT_WARNINGS)
# ---------------------------------------------------------------------------

SUPPRESSED_PATTERNS = [
    "Failed to decrypt message with any known session",
    "Session error",
    "Bad MAC",
]

_suppress = os.environ.get("WHATSAPP_SUPPRESS_DECRYPT_WARNINGS", "1") != "0"

_original_warning = logging.Logger.warning
_original_error = logging.Logger.error


def _filtered_log(level_fn):
    def _log(self, msg, *args, **kwargs):
        if _suppress:
            text = str(msg) + " " + " ".join(str(a) for a in args)
            if any(p in text for p in SUPPRESSED_PATTERNS):
                return
        level_fn(self, msg, *args, **kwargs)
    return _log


logging.Logger.warning = _filtered_log(_original_warning)
logging.Logger.error = _filtered_log(_original_error)

logging.basicConfig(
    level=logging.WARNING,
    format="%(message)s",
)

# ---------------------------------------------------------------------------
# Argument parsing  (mirrors parseArgs() in send.js)
# ---------------------------------------------------------------------------

def parse_args(argv: list[str]) -> dict:
    text_parts = []
    image_path = None
    caption = None
    auth_path = None

    i = 0
    while i < len(argv):
        arg = argv[i]

        if arg.startswith("--image="):
            image_path = arg[len("--image="):] or None
        elif arg == "--image":
            i += 1
            image_path = argv[i] if i < len(argv) else None
        elif arg.startswith("--caption="):
            caption = arg[len("--caption="):] or None
        elif arg == "--caption":
            i += 1
            caption = argv[i] if i < len(argv) else None
        elif arg.startswith("--auth-path="):
            auth_path = arg[len("--auth-path="):] or None
        elif arg == "--auth-path":
            i += 1
            auth_path = argv[i] if i < len(argv) else None
        elif not image_path and _looks_like_image(arg) and os.path.exists(arg):
            image_path = arg
        else:
            text_parts.append(arg)

        i += 1

    return {
        "auth_path": auth_path,
        "image_path": image_path,
        "caption": caption,
        "message": " ".join(text_parts).strip(),
    }


def _looks_like_image(value: str) -> bool:
    return bool(re.search(r"\.(jpg|jpeg|png|gif|webp|bmp)$", value, re.IGNORECASE))


# ---------------------------------------------------------------------------
# Delivery receipt waiter  (mirrors waitForDelivery() in send.js)
# ---------------------------------------------------------------------------

async def wait_for_delivery(sock, key: dict, timeout_ms: int) -> str | None:
    """
    Wait for a DELIVERY_ACK or READ receipt for the given message key.
    Returns 'delivered', 'read', or None on timeout.
    """
    loop = asyncio.get_event_loop()
    result_future: asyncio.Future = loop.create_future()

    def on_update(updates):
        for item in updates:
            if item.get("key", {}).get("id") != key.get("id"):
                continue
            status = item.get("update", {}).get("status")
            # status 3 = DELIVERY_ACK, status 4 = READ
            if status == 4:
                if not result_future.done():
                    result_future.set_result("read")
                return
            if status == 3:
                if not result_future.done():
                    result_future.set_result("delivered")
                return

    sock.ev.on("messages.update", on_update)
    try:
        return await asyncio.wait_for(result_future, timeout=timeout_ms / 1000.0)
    except asyncio.TimeoutError:
        return None
    finally:
        sock.ev.off("messages.update", on_update)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def main():
    raw_args = sys.argv[1:]
    if not raw_args:
        print("Usage: python send.py <phone-number|group-jid|groups> [message]", file=sys.stderr)
        print("   or: python send.py <phone-number|group-jid> --image /path/to/file.jpg [--caption 'Hello']", file=sys.stderr)
        sys.exit(1)

    raw_target = raw_args[0]
    parsed = parse_args(raw_args[1:])

    raw_number = raw_target or os.environ.get("WHATSAPP_NUMBER", "")
    message = parsed["message"] or os.environ.get("WHATSAPP_MESSAGE", "Hello World")
    image_path = parsed["image_path"] or os.environ.get("WHATSAPP_IMAGE_PATH") or None
    caption = parsed["caption"] or os.environ.get("WHATSAPP_CAPTION") or message
    auth_path = parsed["auth_path"] or os.environ.get("WHATSAPP_AUTH_PATH", "auth_info")
    delivery_timeout_ms = int(os.environ.get("WHATSAPP_DELIVERY_TIMEOUT_MS", "15000"))

    if not raw_number:
        print("Usage: python send.py <phone-number|group-jid|groups> [message]", file=sys.stderr)
        sys.exit(1)

    is_group_list_command = raw_number == "groups"
    is_explicit_jid = "@" in raw_number

    phone_number = re.sub(r"\D", "", raw_number)
    if is_group_list_command:
        recipient_jid = None
    elif is_explicit_jid:
        recipient_jid = raw_number
    elif phone_number:
        recipient_jid = f"{phone_number}@s.whatsapp.net"
    else:
        recipient_jid = None

    if not is_group_list_command and not recipient_jid:
        print(
            "Provide a valid phone number with country code, e.g. 15551234567, "
            "or a WhatsApp JID like 123456789@g.us.",
            file=sys.stderr,
        )
        sys.exit(1)

    if image_path and not os.path.exists(image_path):
        print(f"Image file not found: {image_path}", file=sys.stderr)
        sys.exit(1)

    if is_group_list_command:
        print("Preparing WhatsApp group listing.")
    else:
        print(f"Preparing WhatsApp send to {recipient_jid}.")
    print("If a QR code appears, scan it from WhatsApp > Linked Devices.")

    # ------------------------------------------------------------------
    # Auth state
    # ------------------------------------------------------------------
    state, save_creds = await use_multi_file_auth_state(auth_path)

    sent = False
    connecting = False

    def connect():
        nonlocal connecting
        if connecting:
            return
        connecting = True

        sock = make_wa_socket({
            "auth": state,
            "print_qr_in_terminal": False,   # we handle QR display ourselves
        })

        @sock.ev.on("creds.update")
        async def on_creds(creds):
            await save_creds()

        @sock.ev.on("connection.update")
        async def on_connection(update):
            nonlocal sent, connecting

            connection = update.get("connection")
            qr = update.get("qr")
            last_disconnect = update.get("lastDisconnect")

            if qr:
                print("Scan this QR code with WhatsApp on your phone:")
                _print_qr(qr)

            if connection == "open" and not sent:
                sent = True
                try:
                    if is_group_list_command:
                        groups = await sock.group_fetch_all_participating()
                        entries = sorted(groups.values(), key=lambda g: g.get("subject", ""))
                        if not entries:
                            print("No groups found for this linked WhatsApp account.")
                        else:
                            print("Groups for this linked WhatsApp account:")
                            for group in entries:
                                print(f"{group.get('subject', '')} | {group.get('id', '')}")
                        await sock.close()
                        sys.exit(0)

                    # Build message payload
                    if image_path:
                        payload = {
                            "image": {"url": image_path},
                            "caption": caption,
                        }
                    else:
                        payload = {"text": message}

                    response = await sock.send_message(recipient_jid, payload)
                    if image_path:
                        print(f'Image accepted by WhatsApp for {recipient_jid}: "{caption}"')
                    else:
                        print(f'Message accepted by WhatsApp for {recipient_jid}: "{message}"')

                    delivery_status = await wait_for_delivery(
                        sock, response["key"], delivery_timeout_ms
                    )

                    if delivery_status == "delivered":
                        print(f"Delivery confirmed for {recipient_jid}.")
                    elif delivery_status == "read":
                        print(f"Delivery confirmed and message read by {recipient_jid}.")
                    else:
                        secs = round(delivery_timeout_ms / 1000)
                        print(f"No delivery receipt received within {secs}s.")

                    await sock.close()
                    sys.exit(0)

                except Exception as e:
                    print("Failed to send WhatsApp message.", file=sys.stderr)
                    print(str(e), file=sys.stderr)
                    sys.exit(1)

            if connection == "close":
                connecting = False
                error = last_disconnect.get("error") if last_disconnect else None
                status_code = error.get("status_code") if isinstance(error, dict) else None
                logged_out = status_code == DisconnectReason.LOGGED_OUT

                if logged_out:
                    print(
                        f"WhatsApp session logged out. Remove {auth_path}/ and scan the QR code again.",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                if not sent:
                    print("Connection closed during linking. Retrying...")
                    connect()

        asyncio.create_task(sock.connect())

    connect()

    # Keep running until sys.exit() is called from within a handler
    while True:
        await asyncio.sleep(0.1)


def _print_qr(qr_data: str):
    """Print QR code to terminal."""
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(qr_data)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except ImportError:
        # Fallback: print the raw data and a hint
        print(f"[Install 'qrcode' for inline QR display: pip install qrcode]")
        print(f"QR data: {qr_data[:60]}...")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except SystemExit:
        raise
    except Exception as e:
        print(f"Failed to send WhatsApp message.", file=sys.stderr)
        print(str(e), file=sys.stderr)
        sys.exit(1)
