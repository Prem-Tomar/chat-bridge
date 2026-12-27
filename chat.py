"""Local identity handling. Never put a raw Codex conversation ID on the network."""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import time

from board import HERE, request

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PREFIX = "codex://threads/"


def route(thread):
    if not UUID.fullmatch(thread):
        raise ValueError("Expected a local Codex thread UUID")
    return "t-" + hashlib.sha256(thread.encode()).hexdigest()[:40]


def address(dest):
    if dest.startswith(PREFIX):
        return "link:" + route(dest[len(PREFIX) :].lower())
    return dest


def credential(name):
    # Derive distinct local mailbox credentials without storing a thread registry.
    path = HERE / "mailbox.key"
    if not path.exists():
        try:
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as f:
                f.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    seed = path.read_bytes()
    if len(seed) != 32:
        raise RuntimeError("Mailbox key unavailable. Keep the original local key.")
    return hmac.digest(seed, name.encode(), "sha256").hex()


def chat_call(chat, action, **fields):
    if chat == "self":
        chat = PREFIX + os.environ.get("CODEX_THREAD_ID", "")
    if chat.startswith(PREFIX):
        chat = route(chat[len(PREFIX) :].lower())
    elif not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", chat):
        raise ValueError("Use a chat name or a Codex thread link")
    token = credential(chat)
    if action == "register" and re.fullmatch(r"t-[a-f0-9]{40}", chat):
        raise ValueError("Desktop links are registered only by the local desktop listener")
    if "to" in fields:
        fields["to"] = address(fields["to"])
    if "members" in fields:
        fields["members"] = [address(m) for m in fields["members"]]
    return request("/v1/chat", dict(fields, action=action, chat=chat, token=token))


def inbox(chat, after=0, seconds=0):
    until = time.monotonic() + max(0, min(300, seconds))
    while True:
        result = chat_call(chat, "inbox", after=after)
        if result["messages"] or time.monotonic() >= until:
            return result
        time.sleep(min(2, max(0, until - time.monotonic())))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("chat", help="Mailbox name, your Codex link, or self in a Codex shell")
    actions = p.add_subparsers(dest="action", required=True)
    for op in ("register", "directory", "offline", "heartbeat"):
        actions.add_parser(op)
    for op in ("ack", "status"):
        actions.add_parser(op).add_argument("id", type=int)
    for op in ("inbox", "history"):
        sub = actions.add_parser(op)
        sub.add_argument("--after", type=int, default=0)
        if op == "inbox":
            sub.add_argument("--seconds", type=int, default=0)
    sub = actions.add_parser("send")
    sub.add_argument("to")
    sub.add_argument("message")
    sub.add_argument("--key")
    actions.add_parser("presence").add_argument("to")
    sub = actions.add_parser("group")
    sub.add_argument("name")
    sub.add_argument("members", nargs="+")
    args = vars(p.parse_args())
    chat, op = args.pop("chat"), args.pop("action")
    try:
        result = inbox(chat, **args) if op == "inbox" else chat_call(chat, op, **args)
    except (ValueError, RuntimeError, OSError) as exc:
        p.exit(1, f"Chat Bridge: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
