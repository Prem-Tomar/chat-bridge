"""Private, multi-device Chat Bridge engineering board. No execution or file routes."""

import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import socket
import sqlite3
import ssl
import threading
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# The isolated systemd unit runs Python -I. Load only the adjacent bundled module.
_spec = importlib.util.spec_from_file_location(
    "messaging", Path(__file__).with_name("messaging.py")
)
messaging = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(messaging)

DB = os.environ.get("BRIDGE_DATABASE", "/state/board.db")
CLIENTS_FILE = Path(__file__).with_name("clients.txt")
MAX_MESSAGES = 2000
CA_QUERY = b"CHAT-BRIDGE-CA/1\n"


def initialize():
    with closing(sqlite3.connect(DB)) as db:
        db.executescript(messaging.SCHEMA)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, utc TEXT, device TEXT,
            action TEXT, task TEXT, message TEXT);
        CREATE TABLE IF NOT EXISTS claims(task TEXT PRIMARY KEY, device TEXT);
        """)


def post(device, data):
    if not isinstance(data, dict):
        return 400, {"error": "expected object"}
    action, task, message = (data.get(key, "") for key in ("action", "task", "message"))
    if (
        not all(isinstance(x, str) for x in (action, task, message))
        or action not in ("note", "claim", "release", "done")
        or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", task)
        or len(message) > 2000
        or (action == "note" and not message.strip())
        or any(ord(c) < 32 and c != "\n" for c in message)
    ):
        return 400, {"error": "invalid action, task or message"}
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        owner = db.execute("SELECT device FROM claims WHERE task=?", (task,)).fetchone()
        if action == "claim":
            if owner:
                return 409, {"error": "already claimed", "owner": owner[0]}
            if db.execute("SELECT COUNT(*) FROM claims").fetchone()[0] >= 100:
                return 409, {"error": "close an existing task first"}
            db.execute("INSERT INTO claims VALUES (?,?)", (task, device))
        elif action in ("release", "done"):
            if not owner or owner[0] != device:
                return 409, {"error": "only the owner can close a task"}
            db.execute("DELETE FROM claims WHERE task=?", (task,))
        item = db.execute(
            "INSERT INTO events(utc,device,action,task,message) VALUES(?,?,?,?,?)",
            (stamp, device, action, task, message),
        ).lastrowid
        db.execute("DELETE FROM events WHERE id<=?", (item - MAX_MESSAGES,))
        return 201, {"id": item, "device": device}


def board(after):
    with closing(sqlite3.connect(DB)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        owners = dict(db.execute("SELECT task,device FROM claims"))
        events = db.execute(
            "SELECT * FROM events WHERE id>? ORDER BY id LIMIT 100", (after,)
        )
        return {"claims": owners, "events": [dict(row) for row in events]}


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        cert = self.connection.getpeercert()
        if cert:
            self.device = dict(rdn[0] for rdn in cert["subject"]).get("commonName")
            return self.device in CLIENTS_FILE.read_text().splitlines()
        # Only opt-in LAN connections can reach this path. The device label
        # is derived here, never supplied by a client or taken from a message.
        values = self.headers.get_all("Authorization", [])
        match = (
            re.fullmatch(r"Bearer ([0-9a-f]{64})", values[0])
            if len(values) == 1
            else None
        )
        if not self.server.lan_join or not match:
            self.reply(401, {"error": "device identity required"})
            return False
        self.device = "lan-" + hashlib.sha256(match[1].encode("ascii")).hexdigest()[:32]
        return True

    def log_message(self, *args):
        pass  # Keep message bodies and query strings out of logs.

    def reply(self, status, result):
        raw = json.dumps(result).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            self.reply(
                200,
                {"ok": True, "device": self.device, "lan_join": self.server.lan_join},
            )
            return
        match = re.fullmatch(r"/v1/board(?:\?after=([0-9]{1,18}))?", self.path)
        if not match:
            return self.reply(404, {"error": "unknown route"})
        self.reply(200, board(int(match[1] or "0")))

    def do_POST(self):
        if self.path not in ("/v1/board", "/v1/chat", "/v1/routes"):
            return self.reply(404, {"error": "unknown route"})
        length = self.headers.get("Content-Length", "")
        if (
            self.headers.get_content_type() != "application/json"
            or not re.fullmatch(r"[0-9]{1,5}", length)
            or int(length) > 32768
            or "Transfer-Encoding" in self.headers
        ):
            return self.reply(400, {"error": "expected length-delimited JSON"})
        try:
            data = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "invalid JSON"})
        if self.path == "/v1/routes":
            return self.reply(*messaging.sync_routes(DB, self.device, data))
        if self.path == "/v1/chat":
            return self.reply(*messaging.dispatch(DB, self.device, data))
        self.reply(*post(self.device, data))


class BoardServer(ThreadingHTTPServer):
    # Handshake inside each bounded worker, so one stalled client cannot
    # block the accept loop or consume unbounded threads.
    slots = threading.BoundedSemaphore(12)

    def verify_request(self, request, addr):
        return ipaddress.ip_address(addr[0]) in LAN and self.slots.acquire(False)

    def process_request_thread(self, request, addr):
        try:
            request.settimeout(6)
            if self.lan_join and request.recv(1, socket.MSG_PEEK) == CA_QUERY[:1]:
                # Trust on first use. Only the public CA is available before TLS.
                with request.makefile("rb") as reader:
                    if reader.readline(len(CA_QUERY)) == CA_QUERY:
                        request.sendall(self.public_ca)
                return
            with self.context.wrap_socket(request, server_side=True) as conn:
                self.finish_request(conn, addr)
        except (OSError, ssl.SSLError):
            pass
        finally:
            request.close()
            self.slots.release()


if __name__ == "__main__":
    config = json.loads(Path("network.json").read_text())
    ADDRESS = config["host"]
    LAN = ipaddress.IPv4Network(config["network"])
    lan_join = config.get("lan_join", False)
    if type(lan_join) is not bool:
        raise ValueError("lan_join must be a boolean")
    if lan_join and not any(
        LAN.subnet_of(ipaddress.IPv4Network(block))
        for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
    ):
        raise ValueError("LAN joining requires a private IPv4 subnet")
    if ipaddress.IPv4Address(ADDRESS) not in LAN:
        raise ValueError("Network must include the server address")
    initialize()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain("server.crt", "server.key")
    ctx.load_verify_locations("ca.crt")
    ctx.verify_mode = ssl.CERT_OPTIONAL if lan_join else ssl.CERT_REQUIRED
    with BoardServer((ADDRESS, config["port"]), Handler) as service:
        service.lan_join = lan_join
        service.public_ca = b""
        if lan_join:
            certificate = ssl.PEM_cert_to_DER_cert(
                Path("ca.crt").read_text(encoding="ascii")
            )
            service.public_ca = ssl.DER_cert_to_PEM_cert(certificate).encode("ascii")
        service.context = ctx
        service.serve_forever()
