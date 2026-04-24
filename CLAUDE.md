# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Python port of the [@whiskeysockets/baileys](https://github.com/WhiskeySockets/Baileys) WhatsApp Web API library. Implements the full WhatsApp Web protocol stack in pure Python: Noise_XX_25519_AESGCM_SHA256 handshake, binary protocol encoding/decoding, Signal Protocol encryption, auth state management, and the complete messaging/groups/chats API surface.

## Running

```bash
pip install -r requirements.txt
python main.py          # starts the bot — scan QR code to authenticate
```

## Architecture

```
baileys/
  __init__.py           make_wa_socket() factory (top-level API)
  defaults.py           WA constants: version, URLs, timeouts, HKDF keys
  types.py              Dataclasses: WAMessage, Chat, GroupMetadata, etc.
  events.py             Async event emitter (BaileysEventEmitter)
  auth.py               Credential init, useMultiFileAuthState, BufferJSON
  store.py              In-memory store for chats/messages/contacts/groups

  binary/
    constants.py        TAGS, SINGLE_BYTE_TOKENS, DOUBLE_BYTE_TOKENS, TOKEN_MAP
    encoder.py          encodeBinaryNode → bytes
    decoder.py          bytes → BinaryNode (with zlib decompression)
    types.py            BinaryNode TypedDict, helper accessors

  crypto/
    core.py             Curve25519, AES-GCM/CBC/CTR, HKDF, SHA256, HMAC
    noise.py            Noise_XX_25519_AESGCM_SHA256 handshake + TransportState

  socket/
    base.py             WebSocket connect, Noise handshake, QR/pairing code,
                        keep-alive, send_node(), query(), routing
    messages_send.py    send_message(), relay_message(), read receipts,
                        delete/edit, typing indicators
    messages_recv.py    Incoming message decryption, receipt processing,
                        notification routing
    groups.py           groupCreate, groupMetadata, participants CRUD,
                        invite codes, approval queue, ephemeral settings
    chats.py            chatModify, block/unblock, privacy settings,
                        profile updates, star messages, business profiles

  utils/
    jid.py              JID encode/decode/normalize, is_jid_group, etc.
    generics.py         generateMessageId, delay, chunkArray, makesMutex
    messages.py         generateWAMessage, getContentType, buildVCard, etc.
```

### Key design patterns

- **Mixin composition**: `WAFullSocket` inherits from `MessagesSendMixin`, `MessagesRecvMixin`, `GroupsMixin`, `ChatsMixin`, `WASocket` (base). New functionality goes in a new mixin, not in the base.
- **Event-driven**: All socket state flows through `sock.ev` (a `BaileysEventEmitter`). Handlers use `@sock.ev.on("event.name")`.
- **Auth state**: `auth_state = {"creds": dict, "keys": SignalKeyStore}`. `creds` is serialized with `BufferJSON` (handles `bytes` ↔ base64). Persist via `save_creds()` from `use_multi_file_auth_state()`.
- **Binary protocol**: Frames are 3-byte length-prefixed. Strings are token-compressed before encoding. The Noise layer wraps every frame during/after handshake.

## Commands

```bash
# Run the example bot
python main.py

# Run import/unit sanity check
python3 -c "from baileys import make_wa_socket; print('ok')"
```

## Auth state files

Stored in `auth_info/` by default:
- `creds.json` — main credentials (noise key, identity key, registration info)
- `{key_type}.json` — Signal Protocol key stores (pre-keys, sessions, etc.)

Delete the `auth_info/` folder to force a fresh QR scan.
