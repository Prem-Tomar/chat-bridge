"""Exercise an isolated board without contacting any deployed system."""

import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parent


class SetupTests(unittest.TestCase):
    def test_bootstrap(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / ".chat-bridge"
            env = dict(
                os.environ,
                HOME=directory,
                USERPROFILE=directory,
                BRIDGE_DATABASE=str(home / "test.db"),
            )
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            network = json.loads((SOURCE / "network.example.json").read_text())
            network["port"] = port
            (home / "network.json").write_text(json.dumps(network))

            def run(script, *args, check=True):
                return subprocess.run(
                    [sys.executable, script, *args],
                    env=env,
                    cwd=home,
                    capture_output=True,
                    text=True,
                    check=check,
                    timeout=20,
                )

            run(SOURCE / "provision.py")
            run(SOURCE / "provision.py", "peer-test")
            run(SOURCE / "kit.py", "peer")
            with ZipFile(root / "Chat-Bridge-peer.zip") as archive:
                self.assertEqual(
                    set(archive.namelist()),
                    {
                        "client.key",
                        "client.crt",
                        "ca.crt",
                        "network.json",
                        "chat.py",
                        "watch.py",
                        "board.py",
                        "connect.py",
                        "mcp_bridge.py",
                        "CHAT_BRIDGE.md",
                    },
                )
                archive.extractall(home / "guest")
            env2 = dict(env, HOME=str(home / "second"), USERPROFILE=str(home / "second"))
            server = subprocess.Popen(
                [sys.executable, "-I", "-B", "server.py"], env=env, cwd=root / "server"
            )
            try:
                for _ in range(80):
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    self.fail("server did not start")
                owner = root / "owner/board.py"
                self.assertEqual(json.loads(run(owner, "health").stdout)["device"], "owner")
                self.assertNotEqual(
                    run(root / "peer-test/board.py", "health", check=False).returncode, 0
                )
                ctx = ssl.create_default_context(cafile=str(root / "owner/ca.crt"))
                try:
                    with (
                        socket.create_connection(("127.0.0.1", port), timeout=4) as raw,
                        ctx.wrap_socket(raw, server_hostname="127.0.0.1") as conn,
                    ):
                        conn.sendall(b"GET /health HTTP/1.0\r\n\r\n")
                        self.assertFalse(conn.recv(200))
                except (ssl.SSLError, ConnectionResetError):
                    pass
                subprocess.run(
                    [sys.executable, home / "guest/connect.py"],
                    env=env2,
                    check=True,
                    capture_output=True,
                    timeout=20,
                )
                guest = home / "second/.chat-bridge/client/board.py"
                owner_chat = root / "owner/chat.py"
                guest_chat = guest.with_name("chat.py")
                run(owner_chat, "alice", "register")
                run(guest_chat, "bob", "register")
                mid = json.loads(run(owner_chat, "alice", "send", "@peer/bob", "hello").stdout)[
                    "id"
                ]
                self.assertEqual(
                    json.loads(run(guest_chat, "bob", "inbox").stdout)["messages"][0]["id"], mid
                )
                run(guest_chat, "bob", "ack", str(mid))
                self.assertTrue(
                    json.loads(run(owner_chat, "alice", "status", str(mid)).stdout)[
                        "recipients"
                    ][0]["acknowledged"]
                )
                run(owner, "claim", "guide")
                self.assertNotEqual(run(guest, "claim", "guide", check=False).returncode, 0)
                run(guest, "note", "guide", "verified")
                inbox = json.loads(run(owner, "wait", "--after", "1", "--seconds", "1").stdout)
                self.assertEqual(inbox["events"][0]["message"], "verified")
                run(owner, "done", "guide")
                self.assertEqual(json.loads(run(guest, "read").stdout)["claims"], {})
            finally:
                server.terminate()
                server.wait(timeout=10)
