"""
Binary node decoder.
Direct port of src/WABinary/decode.ts
"""

from __future__ import annotations
import zlib
from typing import Any

from .constants import TAGS, SINGLE_BYTE_TOKENS, DOUBLE_BYTE_TOKENS
from .types import BinaryNode

NIBBLE_MAP = "0123456789-."
HEX_MAP = "0123456789ABCDEF"


class BinaryDecoder:
    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0

    def read_byte(self) -> int:
        b = self._data[self._pos]
        self._pos += 1
        return b

    def read_bytes(self, n: int) -> bytes:
        chunk = self._data[self._pos:self._pos + n]
        self._pos += n
        return chunk

    def read_int(self, n: int, big_endian: bool = True) -> int:
        result = 0
        chunk = self.read_bytes(n)
        if big_endian:
            for b in chunk:
                result = (result << 8) | b
        else:
            for b in reversed(chunk):
                result = (result << 8) | b
        return result

    def read_int20(self) -> int:
        b = self.read_bytes(3)
        return ((b[0] & 0x0F) << 16) | (b[1] << 8) | b[2]

    def read_packed8(self, tag: int) -> str:
        start_byte = self.read_byte()
        is_odd = bool(start_byte & 0x80)
        length = start_byte & 0x7F
        result = []
        char_map = NIBBLE_MAP if tag == TAGS["NIBBLE_8"] else HEX_MAP
        for i in range(length):
            b = self.read_byte()
            high = (b >> 4) & 0x0F
            low = b & 0x0F
            result.append(char_map[high])
            if i == length - 1 and is_odd:
                break
            result.append(char_map[low])
        return "".join(result)

    def _read_string_from_chars(self, tag: int) -> str:
        if tag == TAGS["DICTIONARY_0"] or tag == TAGS["DICTIONARY_1"] or \
                tag == TAGS["DICTIONARY_2"] or tag == TAGS["DICTIONARY_3"]:
            dict_idx = tag - TAGS["DICTIONARY_0"]
            tok_idx = self.read_byte()
            tokens = DOUBLE_BYTE_TOKENS[dict_idx]
            if tok_idx < len(tokens):
                return tokens[tok_idx]
            return ""
        elif tag == TAGS["LIST_EMPTY"]:
            return ""
        elif tag == TAGS["BINARY_8"]:
            length = self.read_byte()
            return self.read_bytes(length).decode("utf-8", errors="replace")
        elif tag == TAGS["BINARY_20"]:
            length = self.read_int20()
            return self.read_bytes(length).decode("utf-8", errors="replace")
        elif tag == TAGS["BINARY_32"]:
            length = self.read_int(4)
            return self.read_bytes(length).decode("utf-8", errors="replace")
        elif tag == TAGS["NIBBLE_8"]:
            return self.read_packed8(TAGS["NIBBLE_8"])
        elif tag == TAGS["HEX_8"]:
            return self.read_packed8(TAGS["HEX_8"])
        elif tag == TAGS["JID_PAIR"]:
            user_tag = self.read_byte()
            user = self._read_string_from_chars(user_tag) if user_tag != TAGS["LIST_EMPTY"] else None
            server_tag = self.read_byte()
            server = self._read_string_from_chars(server_tag)
            if user:
                return f"{user}@{server}"
            return server
        elif tag == TAGS["AD_JID"]:
            device = self.read_byte()
            agent = self.read_byte()
            user_tag = self.read_byte()
            user = self._read_string_from_chars(user_tag)
            return f"{user}:{device}:{agent}@s.whatsapp.net"
        elif tag == TAGS["INTEROP_JID"]:
            user_tag = self.read_byte()
            user = self._read_string_from_chars(user_tag)
            device = self.read_int(2)
            agent = self.read_byte()
            return f"{user}:{device}:{agent}@s.whatsapp.net"
        elif tag == TAGS["FB_JID"]:
            user_tag = self.read_byte()
            user = self._read_string_from_chars(user_tag)
            fb_id = self.read_int(8)
            return f"{user}:{fb_id}@lid"
        else:
            # Single-byte token
            if tag < len(SINGLE_BYTE_TOKENS):
                return SINGLE_BYTE_TOKENS[tag]
            return ""

    def _read_content(self, tag: int) -> bytes | str | list | None:
        if tag == TAGS["LIST_EMPTY"]:
            return []
        elif tag == TAGS["LIST_8"] or tag == TAGS["LIST_16"]:
            size = self.read_byte() if tag == TAGS["LIST_8"] else self.read_int(2)
            return self._read_list(size)
        elif tag == TAGS["BINARY_8"]:
            length = self.read_byte()
            return self.read_bytes(length)
        elif tag == TAGS["BINARY_20"]:
            length = self.read_int20()
            return self.read_bytes(length)
        elif tag == TAGS["BINARY_32"]:
            length = self.read_int(4)
            return self.read_bytes(length)
        else:
            return self._read_string_from_chars(tag)

    def _read_list(self, size: int) -> list[BinaryNode]:
        nodes = []
        for _ in range(size):
            nodes.append(self._decode_node())
        return nodes

    def _decode_node(self) -> BinaryNode:
        list_size_tag = self.read_byte()
        if list_size_tag == TAGS["LIST_8"]:
            list_size = self.read_byte()
        elif list_size_tag == TAGS["LIST_16"]:
            list_size = self.read_int(2)
        else:
            raise ValueError(f"Expected list, got tag {list_size_tag}")

        tag_byte = self.read_byte()
        tag = self._read_string_from_chars(tag_byte)

        attrs: dict[str, str] = {}
        num_attrs = (list_size - 1) // 2
        has_content = (list_size % 2) == 0

        for _ in range(num_attrs):
            key_tag = self.read_byte()
            key = self._read_string_from_chars(key_tag)
            val_tag = self.read_byte()
            val = self._read_string_from_chars(val_tag)
            attrs[key] = val

        content: Any = None
        if has_content:
            content_tag = self.read_byte()
            content = self._read_content(content_tag)

        return BinaryNode(tag=tag, attrs=attrs, content=content)

    def decode(self) -> BinaryNode:
        return self._decode_node()


def decompress_if_required(data: bytes) -> bytes:
    """Decompress data if the first byte flag indicates compression."""
    if not data:
        return data
    flag = data[0]
    if flag & 2:
        return zlib.decompress(data[1:])
    return data[1:]


def decode_binary_node(data: bytes) -> BinaryNode:
    """Decode bytes into a BinaryNode. Port of decodeBinaryNode."""
    decompressed = decompress_if_required(data)
    return BinaryDecoder(decompressed).decode()
