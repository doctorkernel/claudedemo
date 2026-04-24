"""
Base WebSocket socket — connection, handshake, keep-alive, QR.
Port of src/Socket/socket.ts  (makeSocket)
"""

from __future__ import annotations
import asyncio
import base64
import json
import logging
import os
import time
from typing import Any, Callable

import websockets
from websockets.client import WebSocketClientProtocol

from ..auth import init_auth_creds, BufferJSON
from ..binary import encode_binary_node, decode_binary_node, BinaryNode
from ..crypto import KeyPair, Curve, NoiseHandler, sha256, hkdf
from ..defaults import (
    WA_VERSION, DEFAULT_BROWSER, WA_WEB_SOCKET_URL,
    NOISE_HEADER, CONNECT_TIMEOUT_MS, KEEP_ALIVE_INTERVAL_MS,
    DEFAULT_QUERY_TIMEOUT_MS, KEY_BUNDLE_TYPE, MIN_PREKEY_COUNT,
    INITIAL_PREKEY_COUNT,
)
from ..events import BaileysEventEmitter
from ..types import DisconnectReason, ConnectionState
from ..utils.generics import (
    delay, generate_uuid, timestamp_now, with_timeout, make_mutex,
)
from ..utils.jid import jid_normalize, jid_decode

logger = logging.getLogger("baileys.socket")


class WASocket:
    """
    Core WhatsApp WebSocket connection.
    Equivalent to makeSocket() in socket.ts.
    """

    def __init__(self, config: dict):
        self.config = config
        self.ev = BaileysEventEmitter()
        self.auth_state: dict = config.get("auth") or {"creds": init_auth_creds(), "keys": None}

        self._ws: WebSocketClientProtocol | None = None
        self._noise: NoiseHandler | None = None
        self._connection_state = ConnectionState()
        self._end_task: asyncio.Task | None = None
        self._keep_alive_task: asyncio.Task | None = None
        self._send_lock = make_mutex()
        self._wait_for_msg: dict[str, asyncio.Future] = {}
        self._wait_for_connection_update: list[asyncio.Future] = []
        self._last_date_time = time.monotonic()
        self._epoch = 0
        self._closed = False

    # ------------------------------------------------------------------
    # Public connection API
    # ------------------------------------------------------------------

    async def connect(self):
        """Open the WebSocket connection and complete the handshake."""
        self._closed = False
        creds = self.auth_state["creds"]

        noise_key = KeyPair(
            private=creds["noiseKey"]["private"],
            public=creds["noiseKey"]["public"],
        )
        routing_info = creds.get("routingInfo")
        self._noise = NoiseHandler(noise_key, routing_info=routing_info)

        url = self.config.get("wa_web_socket_url", WA_WEB_SOCKET_URL)
        headers = {
            "Origin": "https://web.whatsapp.com",
            "Host": "web.whatsapp.com",
            "Sec-WebSocket-Protocol": "chat",
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
        }

        logger.info("Connecting to %s", url)
        try:
            self._ws = await websockets.connect(
                url,
                additional_headers=headers,
                ping_interval=None,
                close_timeout=5,
            )
        except Exception as e:
            logger.error("WebSocket connect failed: %s", e)
            await self._handle_disconnect({"error": e})
            return

        self._update_connection_state(connection="connecting")
        self._end_task = asyncio.create_task(self._recv_loop())
        self._keep_alive_task = asyncio.create_task(self._keep_alive_loop())

        # Initiate Noise handshake
        await self._start_handshake()

    async def close(self, reason: dict | None = None):
        """Close the connection gracefully."""
        self._closed = True
        if self._keep_alive_task:
            self._keep_alive_task.cancel()
        if self._ws:
            await self._ws.close()
        for fut in self._wait_for_connection_update:
            if not fut.done():
                fut.set_result(None)

    # ------------------------------------------------------------------
    # Handshake
    # ------------------------------------------------------------------

    async def _start_handshake(self):
        """Send the initial Noise handshake hello frame."""
        creds = self.auth_state["creds"]
        noise = self._noise

        hello_payload = self._build_hello_payload()
        hello_bytes = self._encode_proto_handshake(hello_payload)
        frame = noise.encode_frame(hello_bytes)
        await self._raw_send(frame)
        logger.debug("Sent handshake hello (%d bytes)", len(frame))

    def _build_hello_payload(self) -> dict:
        """Build ClientHello protobuf dict."""
        creds = self.auth_state["creds"]
        noise = self._noise
        return {
            "clientHello": {
                "ephemeral": noise._key_pair.public,
            }
        }

    def _encode_proto_handshake(self, msg: dict) -> bytes:
        """Encode HandshakeMessage to bytes (simplified proto encoding)."""
        # Real implementation would use protobuf; here we JSON-encode as fallback
        # for structure; actual binary is handled by noise layer
        client_hello = msg.get("clientHello", {})
        ephemeral = client_hello.get("ephemeral", b"")
        # Proto: field 1 (clientHello), field 1 (ephemeral bytes)
        def encode_varint(n: int) -> bytes:
            result = bytearray()
            while True:
                towrite = n & 0x7F
                n >>= 7
                if n:
                    result.append(towrite | 0x80)
                else:
                    result.append(towrite)
                    break
            return bytes(result)

        def encode_len_delim(field_num: int, data: bytes) -> bytes:
            tag = (field_num << 3) | 2
            return encode_varint(tag) + encode_varint(len(data)) + data

        inner = encode_len_delim(1, ephemeral)
        return encode_len_delim(1, inner)

    # ------------------------------------------------------------------
    # Frame & message handling
    # ------------------------------------------------------------------

    async def _recv_loop(self):
        """Main receive loop — processes all incoming WebSocket frames."""
        try:
            async for raw in self._ws:
                self._last_date_time = time.monotonic()
                if isinstance(raw, bytes):
                    await self._noise.decode_frame(raw, self._on_frame)
                elif isinstance(raw, str):
                    logger.debug("Received text frame: %s", raw[:200])
        except websockets.ConnectionClosed as e:
            logger.info("WebSocket closed: %s", e)
            await self._handle_disconnect({"code": e.code, "reason": str(e.reason)})
        except Exception as e:
            logger.exception("Error in recv loop")
            await self._handle_disconnect({"error": e})

    async def _on_frame(self, frame: bytes | BinaryNode):
        """Handle a decrypted frame from the Noise layer."""
        if isinstance(frame, bytes):
            # Still in handshake phase — process server hello
            await self._process_server_hello(frame)
        else:
            # We have a decoded BinaryNode
            await self._process_binary_node(frame)

    async def _process_server_hello(self, data: bytes):
        """Parse ServerHello and complete the Noise handshake."""
        try:
            server_hello = self._decode_server_hello(data)
        except Exception as e:
            logger.error("Failed to decode server hello: %s", e)
            await self.close({"error": e})
            return

        noise = self._noise
        enc_key = noise.process_handshake(server_hello)
        await noise.finish_init()

        # Send ClientFinish
        client_finish = self._build_client_finish(enc_key)
        finish_bytes = self._encode_client_finish(client_finish)
        frame = noise.encode_frame(finish_bytes)
        await self._raw_send(frame)

        # Now send login/registration
        await self._send_connect_node()

    def _decode_server_hello(self, data: bytes) -> dict:
        """Decode HandshakeMessage.serverHello from proto bytes."""
        # Parse proto: field 2 = serverHello, fields 1,2,3 = ephemeral/static/payload
        def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
            result = 0
            shift = 0
            while True:
                b = buf[pos]
                pos += 1
                result |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            return result, pos

        def read_field(buf: bytes, pos: int) -> tuple[int, int, bytes]:
            tag, pos = read_varint(buf, pos)
            field_num = tag >> 3
            wire_type = tag & 0x07
            if wire_type == 2:
                length, pos = read_varint(buf, pos)
                value = buf[pos:pos + length]
                pos += length
                return field_num, pos, value
            return field_num, pos, b""

        # Outer: field 2 = serverHello
        pos = 0
        server_hello_bytes = b""
        while pos < len(data):
            fn, pos, val = read_field(data, pos)
            if fn == 2:
                server_hello_bytes = val
                break

        result = {}
        pos = 0
        while pos < len(server_hello_bytes):
            fn, pos, val = read_field(server_hello_bytes, pos)
            if fn == 1:
                result["ephemeral"] = val
            elif fn == 2:
                result["static"] = val
            elif fn == 3:
                result["payload"] = val

        return result

    def _build_client_finish(self, enc_key: bytes) -> dict:
        creds = self.auth_state["creds"]
        registered = creds.get("registered", False)

        if registered:
            payload = self._build_login_payload(creds)
        else:
            payload = self._build_registration_payload(creds)

        return {
            "clientFinish": {
                "static": enc_key,
                "payload": self._noise.encrypt(payload),
            }
        }

    def _encode_client_finish(self, msg: dict) -> bytes:
        """Encode ClientFinish HandshakeMessage to proto bytes."""
        def encode_varint(n: int) -> bytes:
            result = bytearray()
            while True:
                towrite = n & 0x7F
                n >>= 7
                if n:
                    result.append(towrite | 0x80)
                else:
                    result.append(towrite)
                    break
            return bytes(result)

        def encode_len_delim(field_num: int, data: bytes) -> bytes:
            tag = (field_num << 3) | 2
            return encode_varint(tag) + encode_varint(len(data)) + data

        cf = msg.get("clientFinish", {})
        inner = b""
        if "static" in cf:
            inner += encode_len_delim(1, cf["static"])
        if "payload" in cf:
            inner += encode_len_delim(3, cf["payload"])
        return encode_len_delim(3, inner)

    def _build_login_payload(self, creds: dict) -> bytes:
        """Build ClientPayload for existing session (login)."""
        # Minimal serialization of ClientPayload proto
        def _varint(n: int) -> bytes:
            r = bytearray()
            while True:
                t = n & 0x7F; n >>= 7
                r.append(t | (0x80 if n else 0))
                if not n: break
            return bytes(r)
        def _field(num: int, data: bytes) -> bytes:
            return _varint((num << 3) | 2) + _varint(len(data)) + data
        def _bool_field(num: int, val: bool) -> bytes:
            return _varint((num << 3) | 0) + _varint(1 if val else 0)
        def _uint32_field(num: int, val: int) -> bytes:
            return _varint((num << 3) | 0) + _varint(val)

        version = WA_VERSION
        user_agent = (
            _uint32_field(1, 2)  # platform: WEB
            + _field(3, f"{version[0]}.{version[1]}.{version[2]}".encode())
            + _field(6, DEFAULT_BROWSER[0].encode())
            + _uint32_field(9, version[1])
            + _uint32_field(10, version[2])
        )
        web_info = _uint32_field(1, 0)  # webSubPlatform: WEB_BROWSER

        identity_key = creds.get("signedIdentityKey", {})
        account = creds.get("account", {}) or {}

        payload = (
            _field(5, creds.get("deviceId", "").encode())
            + _field(6, user_agent)
            + _field(9, web_info)
            + _field(18, base64.b64decode(creds.get("advSecretKey", "")) if creds.get("advSecretKey") else b"")
            + _bool_field(22, False)  # not passive
            + _uint32_field(38, int(time.time()))
        )
        return payload

    def _build_registration_payload(self, creds: dict) -> bytes:
        """Build ClientPayload for new device registration."""
        return self._build_login_payload(creds)

    async def _send_connect_node(self):
        """Send the XML connect stanza after the Noise handshake."""
        creds = self.auth_state["creds"]
        registered = creds.get("registered", False)

        if registered:
            node = self._build_login_node(creds)
        else:
            node = self._build_stream_start_node(creds)

        await self.send_node(node)

    def _build_stream_start_node(self, creds: dict) -> BinaryNode:
        version = WA_VERSION
        browser = DEFAULT_BROWSER
        return {
            "tag": "stream:stream",
            "attrs": {
                "to": "s.whatsapp.net",
                "xmlns:stream": "https://schemas.xmlsoap.org/ws/2003/05/stream/",
                "xmlns": "urn:ietf:params:xml:ns:xmpp-streams",
                "version": "1.0",
            },
            "content": None,
        }

    def _build_login_node(self, creds: dict) -> BinaryNode:
        return {
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "xmlns": "urn:xmpp:whatsapp:push",
                "id": generate_uuid()[:8],
            },
            "content": None,
        }

    async def _process_binary_node(self, node: BinaryNode):
        """Route a decoded BinaryNode to the appropriate handler."""
        tag = node.get("tag", "")
        attrs = node.get("attrs", {})
        msg_id = attrs.get("id", "")

        # Resolve pending query waiters
        if msg_id and msg_id in self._wait_for_msg:
            fut = self._wait_for_msg.pop(msg_id)
            if not fut.done():
                fut.set_result(node)

        if tag == "success":
            await self._handle_success(node)
        elif tag == "failure":
            await self._handle_failure(node)
        elif tag == "iq":
            await self._handle_iq(node)
        elif tag == "message":
            await self._handle_message(node)
        elif tag == "receipt":
            await self._handle_receipt(node)
        elif tag == "notification":
            await self._handle_notification(node)
        elif tag == "presence":
            await self._handle_presence(node)
        elif tag == "stream:error":
            await self._handle_stream_error(node)
        elif tag == "chatstate":
            await self._handle_chatstate(node)
        else:
            logger.debug("Unhandled node tag: %s", tag)

    # ------------------------------------------------------------------
    # Node-level handlers (subclasses override these)
    # ------------------------------------------------------------------

    async def _handle_success(self, node: BinaryNode):
        logger.info("Authenticated successfully")
        creds = self.auth_state["creds"]
        creds["registered"] = True
        await self._update_creds()
        self._update_connection_state(connection="open")

        if self.config.get("mark_online_on_connect", True):
            await self.send_presence("available")

        if self.config.get("fire_init_queries", True):
            asyncio.create_task(self._send_init_queries())

    async def _handle_failure(self, node: BinaryNode):
        attrs = node.get("attrs", {})
        status = attrs.get("status", "unknown")
        reason = attrs.get("reason", "")
        logger.warning("Authentication failure: status=%s reason=%s", status, reason)

        disconnect_reason = None
        try:
            code = int(status)
            disconnect_reason = code
        except (ValueError, TypeError):
            pass

        await self._handle_disconnect({
            "status_code": disconnect_reason or 401,
            "message": reason,
        })

    async def _handle_iq(self, node: BinaryNode):
        attrs = node.get("attrs", {})
        iq_type = attrs.get("type", "")
        if iq_type == "set":
            await self._handle_iq_set(node)

    async def _handle_iq_set(self, node: BinaryNode):
        content = node.get("content")
        if not isinstance(content, list):
            return
        for child in content:
            if not isinstance(child, dict):
                continue
            child_tag = child.get("tag", "")
            if child_tag == "pair-device":
                await self._handle_pair_device(child)
            elif child_tag == "pair-success":
                await self._handle_pair_success(child)

    async def _handle_pair_device(self, node: BinaryNode):
        """Handle QR code pairing request."""
        content = node.get("content", [])
        if not isinstance(content, list):
            return

        qr_parts = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("tag") == "ref":
                ref_content = item.get("content")
                if isinstance(ref_content, bytes):
                    qr_parts.append(ref_content.decode())

        if qr_parts:
            creds = self.auth_state["creds"]
            noise_key_b64 = base64.b64encode(creds["noiseKey"]["public"]).decode()
            identity_key_b64 = base64.b64encode(creds["signedIdentityKey"]["public"]).decode()
            adv_key_b64 = creds.get("advSecretKey", "")

            qr = ",".join([qr_parts[0], noise_key_b64, identity_key_b64, adv_key_b64])
            logger.info("QR code generated")

            if self.config.get("print_qr_in_terminal"):
                self._print_qr(qr)

            self._update_connection_state(qr=qr)

    def _print_qr(self, qr_data: str):
        try:
            import qrcode
            qr = qrcode.QRCode()
            qr.add_data(qr_data)
            qr.make()
            qr.print_ascii(invert=True)
        except ImportError:
            logger.info("Install 'qrcode' package to display QR in terminal")
            logger.info("QR data: %s", qr_data[:80] + "...")

    async def _handle_pair_success(self, node: BinaryNode):
        """Handle successful QR scan."""
        logger.info("QR code scanned — pairing successful")
        content = node.get("content", [])
        if not isinstance(content, list):
            return

        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("tag") == "device":
                jid = item.get("attrs", {}).get("jid", "")
                if jid:
                    creds = self.auth_state["creds"]
                    creds["me"] = {"id": jid}
                    creds["registered"] = True
                    await self._update_creds()
                    logger.info("Paired as: %s", jid)

    async def _handle_message(self, node: BinaryNode):
        """Route to message handling — overridden by messages_recv mixin."""
        pass

    async def _handle_receipt(self, node: BinaryNode):
        """Route to receipt handling."""
        pass

    async def _handle_notification(self, node: BinaryNode):
        """Route to notification handling."""
        pass

    async def _handle_presence(self, node: BinaryNode):
        attrs = node.get("attrs", {})
        from_ = attrs.get("from", "")
        type_ = attrs.get("type", "available")
        participant = attrs.get("participant")

        presence_data = {
            "id": from_,
            "presences": {
                participant or from_: {
                    "lastKnownPresence": type_,
                    "lastSeen": attrs.get("last"),
                }
            },
        }
        await self.ev.emit("presence.update", presence_data)

    async def _handle_chatstate(self, node: BinaryNode):
        attrs = node.get("attrs", {})
        from_ = attrs.get("from", "")
        participant = attrs.get("participant", from_)
        content = node.get("content", [])
        if isinstance(content, list) and content:
            state_node = content[0]
            if isinstance(state_node, dict):
                state = state_node.get("tag", "")
                presence_data = {
                    "id": from_,
                    "presences": {participant: {"lastKnownPresence": state}},
                }
                await self.ev.emit("presence.update", presence_data)

    async def _handle_stream_error(self, node: BinaryNode):
        attrs = node.get("attrs", {})
        code = attrs.get("code", "unknown")
        logger.error("Stream error: %s", code)
        await self._handle_disconnect({"code": code})

    # ------------------------------------------------------------------
    # Send helpers
    # ------------------------------------------------------------------

    async def send_node(self, node: BinaryNode):
        """Encode and send a BinaryNode over the encrypted transport."""
        encoded = encode_binary_node(node)
        # Strip the 3-byte length prefix from encoder output — noise layer adds its own
        payload = encoded[3:]
        frame = self._noise.encode_frame(payload)
        await self._raw_send(frame)

    async def _raw_send(self, data: bytes):
        async with self._send_lock:
            if self._ws and not self._ws.closed:
                await self._ws.send(data)

    async def query(
        self,
        node: BinaryNode,
        timeout_ms: int | None = None,
    ) -> BinaryNode:
        """Send a node and wait for a response with the same id."""
        msg_id = node.get("attrs", {}).get("id")
        if not msg_id:
            import uuid
            msg_id = str(uuid.uuid4())[:8]
            node.setdefault("attrs", {})["id"] = msg_id

        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self._wait_for_msg[msg_id] = fut

        await self.send_node(node)
        timeout = (timeout_ms or self.config.get("default_query_timeout_ms", DEFAULT_QUERY_TIMEOUT_MS)) / 1000.0

        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._wait_for_msg.pop(msg_id, None)
            raise TimeoutError(f"Query '{msg_id}' timed out after {timeout}s")

    # ------------------------------------------------------------------
    # Keep-alive
    # ------------------------------------------------------------------

    async def _keep_alive_loop(self):
        interval = self.config.get("keep_alive_interval_ms", KEEP_ALIVE_INTERVAL_MS) / 1000.0
        while not self._closed:
            await asyncio.sleep(interval)
            if self._ws and not self._ws.closed:
                elapsed = time.monotonic() - self._last_date_time
                if elapsed > interval + 5:
                    logger.warning("Keep-alive: no data for %.1fs, disconnecting", elapsed)
                    await self._handle_disconnect({"code": "keep_alive_timeout"})
                    break
                # Send ping
                ping_node: BinaryNode = {
                    "tag": "iq",
                    "attrs": {
                        "to": "s.whatsapp.net",
                        "type": "get",
                        "xmlns": "urn:xmpp:ping",
                        "id": generate_uuid()[:8],
                    },
                    "content": None,
                }
                try:
                    await self.send_node(ping_node)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # State / credential helpers
    # ------------------------------------------------------------------

    def _update_connection_state(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self._connection_state, k, v)
        asyncio.ensure_future(
            self.ev.emit("connection.update", {
                "connection": self._connection_state.connection,
                "qr": self._connection_state.qr,
                "isNewLogin": self._connection_state.isNewLogin,
                "lastDisconnect": self._connection_state.last_disconnect,
                "isOnline": self._connection_state.isOnline,
            })
        )

    async def _update_creds(self):
        await self.ev.emit("creds.update", self.auth_state["creds"])

    async def _handle_disconnect(self, reason: dict):
        self._update_connection_state(
            connection="close",
            last_disconnect={"error": reason, "date": timestamp_now()},
        )
        if self._ws and not self._ws.closed:
            try:
                await self._ws.close()
            except Exception:
                pass

    async def _send_init_queries(self):
        """Fire initial queries after login. Port of fireInitQueries()."""
        try:
            # Fetch props
            await self.query({
                "tag": "iq",
                "attrs": {
                    "to": "s.whatsapp.net",
                    "xmlns": "w",
                    "type": "get",
                    "id": generate_uuid()[:8],
                },
                "content": [{"tag": "props", "attrs": {}, "content": None}],
            }, timeout_ms=60_000)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Presence
    # ------------------------------------------------------------------

    async def send_presence(self, type_: str = "available"):
        """Send presence update."""
        node: BinaryNode = {
            "tag": "presence",
            "attrs": {"type": type_},
            "content": None,
        }
        await self.send_node(node)

    async def subscribe_to_presence(self, jid: str):
        """Subscribe to a contact's presence."""
        node: BinaryNode = {
            "tag": "presence",
            "attrs": {"type": "subscribe", "to": jid},
            "content": None,
        }
        await self.send_node(node)

    # ------------------------------------------------------------------
    # User queries
    # ------------------------------------------------------------------

    async def is_on_whatsapp(self, jids: list[str]) -> list[dict]:
        """Check if phone numbers are on WhatsApp."""
        users = [
            {"tag": "user", "attrs": {"jid": jid}, "content": None}
            for jid in jids
        ]
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "get",
                "xmlns": "usync",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "usync",
                    "attrs": {
                        "sid": generate_uuid()[:8],
                        "mode": "query",
                        "last": "true",
                        "index": "0",
                        "context": "interactive",
                    },
                    "content": [
                        {"tag": "query", "attrs": {}, "content": [
                            {"tag": "devices", "attrs": {"version": "2"}, "content": None},
                        ]},
                        {"tag": "list", "attrs": {}, "content": users},
                    ],
                }
            ],
        })
        return self._parse_usync_result(result)

    def _parse_usync_result(self, result: BinaryNode) -> list[dict]:
        output = []
        content = result.get("content", [])
        if not isinstance(content, list):
            return output
        for child in content:
            if not isinstance(child, dict) or child.get("tag") != "usync":
                continue
            list_node = next(
                (c for c in (child.get("content") or []) if isinstance(c, dict) and c.get("tag") == "list"),
                None,
            )
            if list_node:
                for user in (list_node.get("content") or []):
                    if isinstance(user, dict) and user.get("tag") == "user":
                        jid = user.get("attrs", {}).get("jid", "")
                        output.append({"jid": jid, "exists": bool(jid)})
        return output

    async def fetch_status(self, jid: str) -> dict | None:
        """Fetch a contact's status."""
        result = await self.query({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "get",
                "xmlns": "status",
                "id": generate_uuid()[:8],
            },
            "content": [
                {
                    "tag": "status",
                    "attrs": {"jid": jid},
                    "content": None,
                }
            ],
        })
        content = result.get("content", [])
        if isinstance(content, list) and content:
            status_node = content[0]
            if isinstance(status_node, dict):
                status_content = status_node.get("content")
                if isinstance(status_content, bytes):
                    return {"status": status_content.decode(), "setAt": None}
        return None

    async def fetch_profile_picture_url(self, jid: str, type_: str = "preview") -> str | None:
        """Fetch profile picture URL."""
        try:
            result = await self.query({
                "tag": "iq",
                "attrs": {
                    "to": jid,
                    "type": "get",
                    "xmlns": "w:profile:picture",
                    "id": generate_uuid()[:8],
                },
                "content": [
                    {"tag": "picture", "attrs": {"type": type_, "query": "url"}, "content": None}
                ],
            })
            content = result.get("content", [])
            if isinstance(content, list) and content:
                pic = content[0]
                if isinstance(pic, dict):
                    return pic.get("attrs", {}).get("url")
        except Exception:
            return None
        return None

    # ------------------------------------------------------------------
    # Pairing code
    # ------------------------------------------------------------------

    async def request_pairing_code(self, phone_number: str) -> str:
        """Request a pairing code instead of QR. Port of requestPairingCode()."""
        from ..crypto.core import derive_pairing_code_key
        import os

        phone_number = phone_number.replace("+", "").replace("-", "").replace(" ", "")
        creds = self.auth_state["creds"]

        salt = os.urandom(32)
        key = await derive_pairing_code_key(phone_number, salt)

        # Encrypt ephemeral public key
        from ..crypto.core import aes_encrypt_ctr
        iv = os.urandom(16)
        enc_pub = aes_encrypt_ctr(creds["pairingEphemeralKeyPair"]["public"], key, iv)

        code_bytes = os.urandom(4)
        pairing_code = "-".join([
            code_bytes[:2].hex().upper(),
            code_bytes[2:].hex().upper(),
        ])

        # Send pairing code request
        await self.send_node({
            "tag": "iq",
            "attrs": {
                "to": "s.whatsapp.net",
                "type": "set",
                "id": generate_uuid()[:8],
                "xmlns": "md",
            },
            "content": [
                {
                    "tag": "link_code_companion_reg",
                    "attrs": {
                        "jid": f"{phone_number}@s.whatsapp.net",
                        "stage": "companion_hello",
                        "should_show_push_notification": "false",
                    },
                    "content": [
                        {"tag": "link_code_pairing_wrapped_companion_ephemeral_pub",
                         "attrs": {}, "content": enc_pub},
                        {"tag": "companion_server_auth_key_pub",
                         "attrs": {}, "content": creds["noiseKey"]["public"]},
                        {"tag": "companion_platform_id", "attrs": {}, "content": b"\x01"},
                        {"tag": "link_code_pairing_wrapped_key_salt",
                         "attrs": {}, "content": salt},
                        {"tag": "companion_platform_display",
                         "attrs": {}, "content": b"Chrome (Linux)"},
                    ],
                }
            ],
        })

        creds["pairingCode"] = pairing_code
        await self._update_creds()
        return pairing_code
