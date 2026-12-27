"""Address-only setup checks using loopback, disposable homes and fresh trust roots."""

import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parent


class LanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.proc = None
        self.addCleanup(self.stop)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self.net = dict(host="127.0.0.1", network="127.0.0.0/8", port=self.port)
        (self.home / "network.json").write_text(json.dumps(self.net))
        self.run_client("operator", SOURCE / "provision.py")
        self.server = self.home / "operator/.chat-bridge/server"

    def env(self, who):
        folder = self.home / who
        folder.mkdir(exist_ok=True)
        return dict(
            os.environ,
            HOME=str(folder),
            USERPROFILE=str(folder),
            CODEX_HOME=str(folder / ".codex"),
            BRIDGE_DATABASE=str(self.home / "board.db"),
            PYTHONDONTWRITEBYTECODE="1",
            PATH="",
        )

    def run_client(self, who, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-B", *args],
            cwd=self.home,
            env=self.env(who),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        return p.stdout if ok else p.stderr

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=8)
            self.proc = None

    def start(self, enabled=True):
        self.stop()
        (self.server / "network.json").write_text(
            json.dumps(dict(self.net, lan_join=enabled))
        )
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "server.py"],
            cwd=self.server,
            env=self.env("operator"),
        )
        for _ in range(100):
            self.assertIsNone(self.proc.poll(), "server failed to start")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                    return
            except OSError:
                time.sleep(0.05)
        self.fail("server startup timed out")

    def join(self, name):
        return json.loads(
            self.run_client(
                name,
                SOURCE / "onboard.py",
                "setup",
                "--cli-only",
                "--server",
                self.address,
            )
        )["device"]

    def test_no_kit_and_stable_isolated_identity(self):
        self.start()
        script = SOURCE / "onboard.py"
        result = json.loads(
            self.run_client("first", script, "check", "--server", self.address)
        )
        self.assertFalse(result["installed"])
        self.assertFalse((self.home / "first/.chat-bridge").exists())
        first = self.join("first")
        second = self.join("second")
        self.assertTrue(first.startswith("lan-"))
        self.assertNotEqual(first, second)
        folder = self.home / "first/.chat-bridge/client"
        self.assertFalse((folder / "client.crt").exists())
        self.assertEqual(self.join("first"), first)
        self.assertEqual(
            json.loads(self.run_client("first", folder / "board.py", "health"))[
                "device"
            ],
            first,
        )
        self.assertEqual(
            json.loads(
                self.run_client(
                    "operator", self.server.parent / "owner/board.py", "health"
                )
            )["device"],
            "owner",
        )
        self.run_client("first", folder / "board.py", "claim", "test")
        self.run_client(
            "second",
            self.home / "second/.chat-bridge/client/board.py",
            "done",
            "test",
            ok=False,
        )
        self.run_client("first", folder / "board.py", "done", "test")
        for who, device in (("first", first), ("second", second)):
            script_path = self.home / who / ".chat-bridge/client/chat.py"
            info = json.loads(self.run_client(who, script_path, "team", "register"))
            self.assertEqual(info["address"], f"@{device}/team")
        listing = json.loads(
            self.run_client("first", folder / "chat.py", "team", "directory")
        )
        self.assertIn(f"@{second}/team", {item["address"] for item in listing["chats"]})
        self.run_client("first", script, "check", "--server", "127.0.0.1:1", ok=False)
        self.start(False)
        self.run_client("first", script, "check", ok=False)
        self.run_client(
            "fresh", script, "setup", "--cli-only", "--server", self.address, ok=False
        )
        self.assertFalse((self.home / "fresh/.chat-bridge/client").exists())
        self.start()
        self.assertEqual(self.join("first"), first)

    def test_new_ca_at_same_address_is_not_silently_trusted(self):
        self.start()
        self.join("first")
        ca = self.home / "first/.chat-bridge/client/ca.crt"
        original = ca.read_bytes()
        self.stop()
        self.run_client("other", SOURCE / "provision.py")
        self.server = self.home / "other/.chat-bridge/server"
        self.start()
        err = self.run_client(
            "first", SOURCE / "onboard.py", "check", "--server", self.address, ok=False
        )
        self.assertIn("Certificate verification failed", err)
        self.assertEqual(original, ca.read_bytes())

    def test_rejects_missing_token_and_public_addresses(self):
        self.start()
        ctx = ssl.create_default_context(cafile=str(self.server / "ca.crt"))
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as conn:
            with ctx.wrap_socket(conn, server_hostname="127.0.0.1") as tls:
                tls.sendall(b"GET /v1/board HTTP/1.0\r\n\r\n")
                self.assertIn(b"401", tls.recv(128))
        err = self.run_client(
            "first",
            SOURCE / "onboard.py",
            "check",
            "--server",
            "203.0.113.1:8888",
            ok=False,
        )
        self.assertIn("private IPv4", err)


if __name__ == "__main__":
    unittest.main()
