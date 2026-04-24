"""
BinaryNode type definition.
Port of src/WABinary/types.ts
"""

from __future__ import annotations
from typing import Any, TypedDict


class BinaryNode(TypedDict, total=False):
    tag: str
    attrs: dict[str, str]
    content: list["BinaryNode"] | bytes | str | None


def get_binary_node_child(node: BinaryNode, tag: str) -> BinaryNode | None:
    """Return first child with the given tag."""
    content = node.get("content")
    if not isinstance(content, list):
        return None
    for child in content:
        if isinstance(child, dict) and child.get("tag") == tag:
            return child
    return None


def get_binary_node_children(node: BinaryNode, tag: str) -> list[BinaryNode]:
    """Return all children with the given tag."""
    content = node.get("content")
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict) and c.get("tag") == tag]


def get_all_binary_node_children(node: BinaryNode) -> list[BinaryNode]:
    """Return all children."""
    content = node.get("content")
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict)]


def get_binary_node_child_buffer(node: BinaryNode, tag: str) -> bytes | None:
    child = get_binary_node_child(node, tag)
    if child is None:
        return None
    content = child.get("content")
    return content if isinstance(content, bytes) else None


def get_binary_node_child_uint(node: BinaryNode, tag: str, length: int) -> int | None:
    buf = get_binary_node_child_buffer(node, tag)
    if buf is None or len(buf) < length:
        return None
    result = 0
    for b in buf[:length]:
        result = (result << 8) | b
    return result
