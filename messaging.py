"""Persistent mailboxes. Device identity comes only from the TLS connection."""

import hashlib
import hmac
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
PRESENCE_SECONDS = 90
MAX_MAIL = 10000
SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(
 address TEXT PRIMARY KEY, secret BLOB NOT NULL, seen INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS routes(
 slug TEXT PRIMARY KEY, address TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS members(
 room TEXT NOT NULL, address TEXT NOT NULL, PRIMARY KEY(room,address));
CREATE TABLE IF NOT EXISTS mail(
 id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL, destination TEXT NOT NULL,
 message TEXT NOT NULL, sent TEXT NOT NULL, retry_key TEXT, UNIQUE(sender,retry_key));
CREATE TABLE IF NOT EXISTS receipts(
 id INTEGER NOT NULL REFERENCES mail(id) ON DELETE CASCADE,
 address TEXT NOT NULL, delivered TEXT, acknowledged TEXT, PRIMARY KEY(id,address));
CREATE INDEX IF NOT EXISTS unread ON receipts(address,acknowledged,id);
"""


def error(code, message):
    return code, {"error": message}


def slug(text):
    return isinstance(text, str) and SLUG.fullmatch(text)


ROUTE = re.compile(r"t-[0-9a-f]{40}")


def resolve(db, value):
    if isinstance(value, str) and value.startswith("link:"):
        row = db.execute("SELECT address FROM routes WHERE slug=?", (value[5:],)).fetchone()
        return row[0] if row else None
    return value


def sync_routes(db_path, device, data):
    """Register opaque aliases locally verified by the desktop client. No message content."""
    if (
        not isinstance(data, dict)
        or not 1 <= len(data) <= 200
        or not all(
            ROUTE.fullmatch(k) and isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
            for k, v in data.items()
        )
    ):
        return error(400, "invalid routes")
    now = int(time.time())
    pending = {}
    conflicts = []
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        total = db.execute("SELECT count(*) FROM routes").fetchone()[0]
        for name, token in data.items():
            me = f"@{device}/{name}"
            secret = hashlib.sha256(token.encode()).digest()
            existing = db.execute(
                "SELECT r.address,c.secret FROM routes r JOIN chats c ON c.address=r.address WHERE r.slug=?",
                (name,),
            ).fetchone()
            if existing:
                if existing[0] != me or not hmac.compare_digest(existing[1], secret):
                    conflicts.append(name)
                    continue
                db.execute(
                    "UPDATE chats SET seen=? WHERE address=? AND seen<?", (now, me, now - 30)
                )
            elif total < 20000:
                db.execute("INSERT INTO chats VALUES(?,?,?)", (me, secret, now))
                db.execute("INSERT INTO routes VALUES(?,?)", (name, me))
                total += 1
            else:
                conflicts.append(name)
                continue
            mid = db.execute(
                "SELECT max(id) FROM receipts WHERE address=? AND acknowledged IS NULL", (me,)
            ).fetchone()[0]
            if mid:
                pending[name] = mid
    return 200, {"pending": pending, "conflicts": conflicts}


def dispatch(db_path, device, payload):
    if not isinstance(payload, dict):
        return error(400, "expected object")
    name, token, action = (payload.get(k) for k in ("chat", "token", "action"))
    if not slug(name) or not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
        return error(400, "invalid mailbox credentials")
    if not isinstance(action, str):
        return error(400, "missing action")
    me = f"@{device}/{name}"
    secret = hashlib.sha256(token.encode()).digest()
    now = int(time.time())
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(sqlite3.connect(db_path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT secret FROM chats WHERE address=?", (me,)).fetchone()
        if not row:
            if action != "register" or ROUTE.fullmatch(name):
                return error(403, "register this chat first")
            if (
                db.execute(
                    "SELECT count(*) FROM chats WHERE address NOT IN (SELECT address FROM routes)"
                ).fetchone()[0]
                >= 500
            ):
                return error(409, "chat directory full")
            db.execute("INSERT INTO chats VALUES (?,?,?)", (me, secret, now))
        elif not hmac.compare_digest(row["secret"], secret):
            return error(403, "mailbox belongs to a different identity")
        else:
            db.execute(
                "UPDATE chats SET seen=? WHERE address=?",
                (0 if action == "offline" else now, me),
            )
        if action in ("register", "offline", "heartbeat"):
            return 200, {
                "address": me,
                "online": action != "offline",
                "lease_seconds": PRESENCE_SECONDS,
            }
        if action == "presence":
            target = resolve(db, payload.get("to"))
            if not isinstance(target, str):
                return error(404, "unknown recipient")
            found = db.execute("SELECT seen FROM chats WHERE address=?", (target,)).fetchone()
            if not found:
                return error(404, "unknown recipient")
            return 200, {"address": target, "online": found[0] > now - PRESENCE_SECONDS}
        if action == "directory":
            chats = [
                {
                    "address": r["address"],
                    "online": r["seen"] > now - PRESENCE_SECONDS,
                    "last_seen": r["seen"] or None,
                }
                for r in db.execute(
                    "SELECT address,seen FROM chats WHERE address NOT IN (SELECT address FROM routes) ORDER BY address"
                )
            ]
            groups = {}
            for room, address in db.execute(
                "SELECT room,address FROM members WHERE room IN (SELECT room FROM members WHERE address=?) ORDER BY room,address",
                (me,),
            ):
                groups.setdefault(room, []).append(address)
            return 200, {"address": me, "chats": chats, "groups": groups}
        if action == "group":
            group = payload.get("name")
            peers = payload.get("members")
            if (
                not slug(group)
                or not isinstance(peers, list)
                or not 1 <= len(peers) <= 31
                or not all(isinstance(p, str) for p in peers)
            ):
                return error(400, "provide a group name and 1 to 31 other chat addresses")
            room = f"#{device}/{group}"
            people = {resolve(db, p) for p in peers} | {me}
            if len(people) < 2 or any(
                not db.execute("SELECT 1 FROM chats WHERE address=?", (p,)).fetchone()
                for p in people
            ):
                return error(400, "include at least one other registered chat")
            if db.execute("SELECT 1 FROM members WHERE room=?", (room,)).fetchone():
                return error(409, "group name already in use")
            if db.execute("SELECT count(DISTINCT room) FROM members").fetchone()[0] >= 500:
                return error(409, "group directory full")
            db.executemany("INSERT INTO members VALUES (?,?)", ((room, p) for p in people))
            return 201, {"address": room, "members": sorted(people)}
        if action == "send":
            dest, body, key = (payload.get(k) for k in ("to", "message", "key"))
            if (
                not isinstance(dest, str)
                or not isinstance(body, str)
                or not body.strip()
                or len(body) > 2000
                or any((ord(c) < 32 and c != "\n") or 0xD800 <= ord(c) <= 0xDFFF for c in body)
                or (key is not None and not slug(key))
            ):
                return error(400, "invalid address, message or retry key")
            dest = resolve(db, dest)
            if not dest:
                return error(
                    404, "unknown link, check the other computer has enabled desktop delivery"
                )
            if key:
                old = db.execute(
                    "SELECT id,destination,message FROM mail WHERE sender=? AND retry_key=?",
                    (me, key),
                ).fetchone()
                if old:
                    if old["destination"] != dest or old["message"] != body:
                        return error(409, "retry key used with different content")
                    return 200, {"id": old["id"], "duplicate": True}
            if dest.startswith("#"):
                people = {
                    r[0]
                    for r in db.execute("SELECT address FROM members WHERE room=?", (dest,))
                }
                if me not in people:
                    return error(403, "group unavailable")
                people.remove(me)
            elif (
                dest != me
                and db.execute("SELECT 1 FROM chats WHERE address=?", (dest,)).fetchone()
            ):
                people = {dest}
            else:
                return error(404, "unknown recipient or self-address")
            # Never evict a message before every recipient acknowledges it.
            if db.execute("SELECT count(*) FROM mail").fetchone()[0] >= MAX_MAIL:
                deleted = db.execute("""DELETE FROM mail WHERE id=(SELECT m.id FROM mail m
                    WHERE NOT EXISTS (SELECT 1 FROM receipts r WHERE r.id=m.id AND acknowledged IS NULL)
                    ORDER BY m.id LIMIT 1)""").rowcount
                if not deleted:
                    return error(409, "queue full, acknowledge outstanding mail")
            mid = db.execute(
                "INSERT INTO mail(sender,destination,message,sent,retry_key) VALUES (?,?,?,?,?)",
                (me, dest, body, stamp, key),
            ).lastrowid
            db.executemany(
                "INSERT INTO receipts(id,address) VALUES (?,?)", ((mid, p) for p in people)
            )
            return 201, {"id": mid, "sender": me, "to": dest, "recipients": len(people)}
        if action in ("inbox", "peek", "history"):
            after = payload.get("after", 0)
            if type(after) != int or not 0 <= after < 2**63:
                return error(400, "invalid cursor")
            if action == "history":
                rows = db.execute(
                    """SELECT m.id,m.sender,m.destination AS 'to',m.message,m.sent,r.acknowledged
                  FROM mail m LEFT JOIN receipts r ON m.id=r.id AND r.address=?
                  WHERE m.id>? AND (m.sender=? OR r.address=?) ORDER BY m.id LIMIT 50""",
                    (me, after, me, me),
                )
            else:
                rows = db.execute(
                    """SELECT m.id,m.sender,m.destination AS 'to',m.message,m.sent
                   FROM receipts r JOIN mail m ON m.id=r.id WHERE r.address=? AND r.acknowledged IS NULL
                   AND r.id>? ORDER BY r.id LIMIT 50""",
                    (me, after),
                )
            items = [dict(r) for r in rows]
            if action == "inbox":
                db.executemany(
                    "UPDATE receipts SET delivered=COALESCE(delivered,?) WHERE id=? AND address=?",
                    ((stamp, m["id"], me) for m in items),
                )
            if action == "peek":
                items = [{"id": m["id"], "sender": m["sender"]} for m in items]
            return 200, {
                "address": me,
                "messages": items,
                "cursor": items[-1]["id"] if items else after,
            }
        if action in ("ack", "status"):
            mid = payload.get("id")
            if type(mid) != int or not 0 < mid < 2**63:
                return error(400, "invalid message id")
            if action == "ack":
                receipt = db.execute(
                    "SELECT delivered,acknowledged FROM receipts WHERE id=? AND address=?",
                    (mid, me),
                ).fetchone()
                if not receipt:
                    return error(404, "receipt unavailable")
                if not receipt["delivered"]:
                    return error(409, "retrieve message before acknowledging")
                db.execute(
                    "UPDATE receipts SET acknowledged=COALESCE(acknowledged,?) WHERE id=? AND address=?",
                    (stamp, mid, me),
                )
                return 200, {"id": mid, "acknowledged": receipt["acknowledged"] or stamp}
            if not db.execute(
                "SELECT 1 FROM mail WHERE id=? AND sender=?", (mid, me)
            ).fetchone():
                return error(404, "message unavailable")
            rows = db.execute(
                "SELECT address,delivered,acknowledged FROM receipts WHERE id=? ORDER BY address",
                (mid,),
            )
            return 200, {"id": mid, "recipients": [dict(r) for r in rows]}
        return error(400, "unknown chat action")
