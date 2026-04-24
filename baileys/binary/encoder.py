"""
Binary node encoder.
Direct port of src/WABinary/encode.ts
"""

from __future__ import annotations
import struct
from typing import TYPE_CHECKING

from .constants import TAGS, TOKEN_MAP, DOUBLE_BYTE_TOKENS

if TYPE_CHECKING:
    from .types import BinaryNode

NIBBLE_MAP = "0123456789-."
HEX_MAP = "0123456789ABCDEF"


def _pack_nibbles(value: str, map_str: str) -> tuple[bool, bytes]:
    """Pack a string using nibble encoding if possible."""
    if len(value) > 2 * TAGS["PACKED_MAX"]:
        return False, b""
    result = bytearray()
    for i in range(0, len(value), 2):
        high = map_str.find(value[i])
        if high < 0:
            return False, b""
        if i + 1 < len(value):
            low = map_str.find(value[i + 1])
            if low < 0:
                return False, b""
        else:
            low = 15  # padding
        result.append((high << 4) | low)
    return True, bytes(result)


class BinaryEncoder:
    def __init__(self):
        self._data = bytearray()

    def push_byte(self, b: int):
        self._data.append(b & 0xFF)

    def push_int(self, value: int, n: int, big_endian: bool = True):
        buf = bytearray(n)
        for i in range(n - 1, -1, -1) if big_endian else range(n):
            buf[i] = value & 0xFF
            value >>= 8
        self._data.extend(buf)

    def push_bytes(self, data: bytes | bytearray):
        self._data.extend(data)

    def push_int16(self, value: int):
        self._data.extend(struct.pack(">H", value & 0xFFFF))

    def push_int20(self, value: int):
        self._data.extend([
            (value >> 16) & 0xFF,
            (value >> 8) & 0xFF,
            value & 0xFF,
        ])

    def write_byte_length(self, length: int):
        if length < 256:
            self.push_byte(TAGS["BINARY_8"])
            self.push_byte(length)
        elif length < (1 << 20):
            self.push_byte(TAGS["BINARY_20"])
            self.push_int20(length)
        else:
            self.push_byte(TAGS["BINARY_32"])
            self.push_int(length, 4)

    def _write_string_raw(self, s: str):
        encoded = s.encode("utf-8")
        self.write_byte_length(len(encoded))
        self.push_bytes(encoded)

    def _write_jid(self, user: str | None, server: str):
        self.push_byte(TAGS["JID_PAIR"])
        if user:
            self._write_string(user)
        else:
            self.push_byte(TAGS["LIST_EMPTY"])
        self._write_string(server)

    def _write_string(self, value: str):
        # Check token map first
        if value in TOKEN_MAP:
            tok = TOKEN_MAP[value]
            if "dict" in tok:
                dict_idx = tok["dict"]
                self.push_byte(TAGS[f"DICTIONARY_{dict_idx}"])
                self.push_byte(tok["index"])
            else:
                self.push_byte(tok["index"])
            return

        # Try nibble packing (digits, '-', '.')
        ok, packed = _pack_nibbles(value, NIBBLE_MAP)
        if ok:
            self.push_byte(TAGS["NIBBLE_8"])
            n = len(value)
            is_odd = n % 2 != 0
            self.push_byte((128 if is_odd else 0) | len(packed))
            self.push_bytes(packed)
            return

        # Try hex packing (0-9, A-F)
        ok, packed = _pack_nibbles(value.upper(), HEX_MAP)
        if ok and all(c in HEX_MAP for c in value.upper()):
            self.push_byte(TAGS["HEX_8"])
            n = len(value)
            is_odd = n % 2 != 0
            self.push_byte((128 if is_odd else 0) | len(packed))
            self.push_bytes(packed)
            return

        self._write_string_raw(value)

    def _write_list_start(self, list_size: int):
        if list_size == 0:
            self.push_byte(TAGS["LIST_EMPTY"])
        elif list_size < 256:
            self.push_byte(TAGS["LIST_8"])
            self.push_byte(list_size)
        else:
            self.push_byte(TAGS["LIST_16"])
            self.push_int16(list_size)

    def _get_node_size(self, node: "BinaryNode") -> int:
        """Count attributes + 1 (tag) + 1 if content exists."""
        n = 2 * len(node.get("attrs", {})) + 1
        content = node.get("content")
        if content is not None:
            n += 1
        return n

    def encode_node(self, node: "BinaryNode"):
        size = self._get_node_size(node)
        self._write_list_start(size)
        self._write_string(node["tag"])

        attrs = node.get("attrs", {})
        for key, val in attrs.items():
            if val is None:
                continue
            self._write_string(key)
            self._write_string(str(val))

        content = node.get("content")
        if content is None:
            return

        if isinstance(content, list):
            # Filter None children
            children = [c for c in content if c is not None]
            self._write_list_start(len(children))
            for child in children:
                self.encode_node(child)
        elif isinstance(content, (bytes, bytearray)):
            self.write_byte_length(len(content))
            self.push_bytes(content)
        elif isinstance(content, str):
            self._write_string(content)
        else:
            raise ValueError(f"Unsupported content type: {type(content)}")

    def get_bytes(self) -> bytes:
        return bytes(self._data)


def encode_binary_node(node: "BinaryNode") -> bytes:
    """Encode a BinaryNode to bytes. Port of encodeBinaryNode."""
    enc = BinaryEncoder()
    enc.encode_node(node)
    data = enc.get_bytes()
    # Prepend 3-byte big-endian length
    length = len(data)
    header = bytes([(length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])
    return header + data
