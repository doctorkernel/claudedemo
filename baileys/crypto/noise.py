"""
Noise Protocol XX handshake handler.
Direct port of src/Utils/noise-handler.ts
"""

from __future__ import annotations
import asyncio
import logging
import struct
from typing import Callable, Awaitable

from ..binary.decoder import decode_binary_node
from ..binary.types import BinaryNode
from ..crypto.core import (
    KeyPair, Curve,
    aes_encrypt_gcm, aes_decrypt_gcm,
    hkdf, sha256,
)

logger = logging.getLogger("baileys.noise")

IV_LENGTH = 12
EMPTY = b""

WA_CERT_DETAILS = {
    "NOISE_INTERMEDIATE": bytes.fromhex(
        "0a2408001220ede78c7d38bfc60a4f86af8f2b3d80f60fabe76e9b"
        "77aca94ae66d7ad64b14c21220a18fd2b285b9c7fa37e83a1d65e5"
        "a46e45f1a03f5f5ba7c7ec0c2e4a09bb8f"
    ),
}


def _generate_iv(counter: int) -> bytes:
    iv = bytearray(IV_LENGTH)
    iv[8] = (counter >> 24) & 0xFF
    iv[9] = (counter >> 16) & 0xFF
    iv[10] = (counter >> 8) & 0xFF
    iv[11] = counter & 0xFF
    return bytes(iv)


class TransportState:
    """Manages symmetric encryption after the handshake completes."""

    def __init__(self, enc_key: bytes, dec_key: bytes):
        self._enc_key = enc_key
        self._dec_key = dec_key
        self._write_counter = 0
        self._read_counter = 0
        self._iv = bytearray(IV_LENGTH)

    def _make_write_iv(self) -> bytes:
        c = self._write_counter
        self._write_counter += 1
        iv = bytearray(IV_LENGTH)
        iv[8] = (c >> 24) & 0xFF
        iv[9] = (c >> 16) & 0xFF
        iv[10] = (c >> 8) & 0xFF
        iv[11] = c & 0xFF
        return bytes(iv)

    def _make_read_iv(self) -> bytes:
        c = self._read_counter
        self._read_counter += 1
        iv = bytearray(IV_LENGTH)
        iv[8] = (c >> 24) & 0xFF
        iv[9] = (c >> 16) & 0xFF
        iv[10] = (c >> 8) & 0xFF
        iv[11] = c & 0xFF
        return bytes(iv)

    def encrypt(self, plaintext: bytes) -> bytes:
        return aes_encrypt_gcm(plaintext, self._enc_key, self._make_write_iv(), EMPTY)

    def decrypt(self, ciphertext: bytes) -> bytes:
        return aes_decrypt_gcm(ciphertext, self._dec_key, self._make_read_iv(), EMPTY)


class NoiseHandler:
    """
    Full Noise_XX_25519_AESGCM_SHA256 handshake and transport.
    Port of makeNoiseHandler() from noise-handler.ts.
    """

    NOISE_MODE = b"Noise_XX_25519_AESGCM_SHA256\x00\x00\x00\x00"
    NOISE_HEADER = bytes([6, 0, 0, 6, 3])  # WA protocol header

    def __init__(self, key_pair: KeyPair, routing_info: bytes | None = None):
        self._key_pair = key_pair
        data = self.NOISE_MODE
        self._hash: bytes = data if len(data) == 32 else sha256(data)
        self._salt: bytes = self._hash
        self._enc_key: bytes = self._hash
        self._dec_key: bytes = self._hash
        self._counter = 0
        self._sent_intro = False
        self._in_bytes = b""
        self._transport: TransportState | None = None
        self._is_waiting_for_transport = False
        self._pending_on_frame: Callable | None = None

        # Build intro header
        if routing_info:
            ri_len = len(routing_info)
            header = bytearray(7 + ri_len + len(self.NOISE_HEADER))
            header[0:2] = b"ED"
            header[2] = 0
            header[3] = 1
            header[4] = (ri_len >> 16) & 0xFF
            header[5] = (ri_len >> 8) & 0xFF
            header[6] = ri_len & 0xFF
            header[7:7 + ri_len] = routing_info
            header[7 + ri_len:] = self.NOISE_HEADER
            self._intro_header = bytes(header)
        else:
            self._intro_header = self.NOISE_HEADER

        self._authenticate(self.NOISE_HEADER)
        self._authenticate(key_pair.public)

    # ------------------------------------------------------------------
    # Internal cryptographic helpers
    # ------------------------------------------------------------------

    def _authenticate(self, data: bytes):
        if self._transport is None:
            self._hash = sha256(self._hash + data)

    def _local_hkdf(self, data: bytes) -> tuple[bytes, bytes]:
        key = hkdf(data, 64, salt=self._salt, info=b"")
        return key[:32], key[32:]

    def _mix_into_key(self, data: bytes):
        write, read = self._local_hkdf(data)
        self._salt = write
        self._enc_key = read
        self._dec_key = read
        self._counter = 0

    def encrypt(self, plaintext: bytes) -> bytes:
        if self._transport:
            return self._transport.encrypt(plaintext)
        iv = _generate_iv(self._counter)
        self._counter += 1
        result = aes_encrypt_gcm(plaintext, self._enc_key, iv, self._hash)
        self._authenticate(result)
        return result

    def decrypt(self, ciphertext: bytes) -> bytes:
        if self._transport:
            return self._transport.decrypt(ciphertext)
        iv = _generate_iv(self._counter)
        self._counter += 1
        result = aes_decrypt_gcm(ciphertext, self._dec_key, iv, self._hash)
        self._authenticate(ciphertext)
        return result

    # ------------------------------------------------------------------
    # Frame encoding / decoding
    # ------------------------------------------------------------------

    def encode_frame(self, data: bytes) -> bytes:
        """Wrap data in a 3-byte length-prefixed frame, encrypting if transport active."""
        if self._transport:
            data = self._transport.encrypt(data)
        length = len(data)
        frame_header = bytes([(length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])
        if not self._sent_intro:
            self._sent_intro = True
            return self._intro_header + frame_header + data
        return frame_header + data

    async def decode_frame(
        self,
        new_data: bytes,
        on_frame: Callable[[bytes | BinaryNode], Awaitable[None]],
    ):
        """Buffer and process incoming raw bytes into frames."""
        self._in_bytes += new_data

        if self._is_waiting_for_transport:
            self._pending_on_frame = on_frame
            return

        await self._process_data(on_frame)

    async def _process_data(self, on_frame: Callable):
        while True:
            if len(self._in_bytes) < 3:
                return
            size = (self._in_bytes[0] << 16) | (self._in_bytes[1] << 8) | self._in_bytes[2]
            if len(self._in_bytes) < size + 3:
                return

            frame: bytes | BinaryNode = self._in_bytes[3:3 + size]
            self._in_bytes = self._in_bytes[3 + size:]

            if self._transport:
                decrypted = self._transport.decrypt(frame)
                frame = decode_binary_node(decrypted)

            await on_frame(frame)

    # ------------------------------------------------------------------
    # Handshake
    # ------------------------------------------------------------------

    def process_handshake(self, server_hello: dict) -> bytes:
        """
        Process the server's Hello message.
        Returns the encrypted client finish payload.
        Port of processHandshake().
        """
        ephemeral = server_hello["ephemeral"]
        static_enc = server_hello["static"]
        payload_enc = server_hello["payload"]

        self._authenticate(ephemeral)
        self._mix_into_key(Curve.shared_key(self._key_pair.private, ephemeral))

        dec_static = self.decrypt(static_enc)
        self._mix_into_key(Curve.shared_key(self._key_pair.private, dec_static))

        cert_decoded = self.decrypt(payload_enc)
        # Skip certificate validation for now (would need proto parsing)
        logger.debug("Handshake cert decoded (%d bytes)", len(cert_decoded))

        # Encrypt our public key
        enc_key = self.encrypt(self._key_pair.public)
        self._mix_into_key(Curve.shared_key(self._key_pair.private, ephemeral))

        return enc_key

    async def finish_init(self):
        """Transition to transport-encrypted mode."""
        self._is_waiting_for_transport = True
        write, read = self._local_hkdf(b"\x00" * 0)
        self._transport = TransportState(write, read)
        self._is_waiting_for_transport = False
        logger.debug("Noise handler transitioned to Transport state")

        if self._pending_on_frame:
            pending = self._pending_on_frame
            self._pending_on_frame = None
            await self._process_data(pending)
