"""Exercise a disposable loopback installation. No real client folders or messages."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
BIN = Path(os.environ["CHAT_BRIDGE_CLIENT_EXE"])
LEGACY = HERE.parent


class Setup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.exe = self.home / "bridge-setup.exe"
        shutil.copyfile(HERE / "target/release/bridge-setup.exe", self.exe)
        self.first = self.profile("first", "1")
        self.second = self.profile("second", "2")
        self.owner = self.profile("authority", "3")
        self.root = self.home / "authority/.chat-bridge"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        (self.home / "network.json").write_text(
            json.dumps(dict(host="127.0.0.1", network="127.0.0.0/8", port=port))
        )
        self.call(self.owner, sys.executable, LEGACY / "provision.py")
        self.call(self.owner, sys.executable, LEGACY / "kit.py", "peer")
        self.call(self.owner, BIN, "--root", self.root, "provision", "peer-test")
        self.call(self.owner, BIN, "--root", self.root, "kit", "peer-test")
        (self.root / "server/clients.txt").write_text("owner\npeer\npeer-test\n")
        self.server = f"127.0.0.1:{port}"
        config = self.root / "server/network.json"
        config.write_text(
            json.dumps(dict(json.loads(config.read_text()), lan_join=True))
        )
        self.zip = self.root / "Chat-Bridge-peer.zip"
        self.zip2 = self.root / "Chat-Bridge-peer-test.zip"
        der = ssl.PEM_cert_to_DER_cert((self.root / "server/ca.crt").read_text())
        self.pin = self.home / "trusted-ca.sha256"
        self.pin.write_text(hashlib.sha256(der).hexdigest())
        proc = subprocess.Popen(
            [
                BIN,
                "--dir",
                self.root / "server",
                "serve",
                "--database",
                self.home / "test.db",
            ],
            env=self.owner,
            cwd=self.home,
        )
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.terminate)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    return
            except OSError:
                time.sleep(0.03)
        self.fail("loopback server failed")

    def profile(self, name, digit):
        home = self.home / name
        codex = home / ".codex"
        codex.mkdir(parents=True)
        return dict(
            os.environ,
            HOME=str(home),
            USERPROFILE=str(home),
            CODEX_HOME=str(codex),
            CODEX_THREAD_ID="11111111-1111-1111-1111-" + digit * 12,
            PYTHONDONTWRITEBYTECODE="1",
        )

    def call(self, env, *cmd, ok=True):
        p = subprocess.run(
            cmd, env=env, cwd=self.home, capture_output=True, timeout=30, text=True
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr + p.stdout)
        return p.stdout if ok else p.stderr

    def test_lan_setup(self):
        args = ("--server", self.server)
        root = self.home / "first/.chat-bridge"
        pin = self.pin.read_bytes()
        self.pin.write_text("0" * 64)
        self.assertIn(
            "different certificate authority",
            self.call(self.first, self.exe, "named-only", *args, ok=False),
        )
        self.pin.write_bytes(pin)
        self.assertIn(
            "Authenticated as lan-", self.call(self.first, self.exe, "check", *args)
        )
        self.assertFalse(root.exists())
        result = self.call(self.first, self.exe, "named-only", *args)
        first = result.splitlines()[0]
        self.assertTrue(first.startswith("Authenticated as lan-"))
        self.assertIn(first, self.call(self.first, self.exe, "named-only", *args))
        self.call(self.first, self.exe, "check", "--server", "127.0.0.1:1", ok=False)
        self.call(self.first, self.exe, "named-only", self.zip, ok=False)
        self.assertIn(first, self.call(self.first, self.exe, "check"))
        self.assertFalse((root / "client/client.crt").exists())

    def test_safety(self):
        self.assertIn(
            "Connection check passed",
            self.call(self.first, self.exe, "check", self.zip),
        )
        err = self.call(self.first, self.exe, "named-only", ok=False)
        self.assertIn("No paired client", err)
        source = self.home / "source.zip"
        with zipfile.ZipFile(source, "w") as z:
            z.writestr("main.rs", "test")
        err = self.call(self.first, self.exe, "named-only", source, ok=False)
        self.assertIn("source ZIP", err)
        self.pin.write_text("0" * 64)
        err = self.call(self.first, self.exe, "named-only", self.zip, ok=False)
        self.assertIn("different certificate authority", err)
        self.assertFalse((self.home / "first/.chat-bridge").exists())
        self.assertFalse((self.home / "first/.codex/config.toml").exists())

    def test_pair_twice_and_discover_without_sending(self):
        old = self.home / "first/.codex/AGENTS.md"
        old.write_text("Keep my rules.\n")
        override = self.home / "second/.codex/AGENTS.override.md"
        override.write_text("Custom override")
        for env, kit, rules in [
            (self.first, self.zip, old),
            (self.second, self.zip2, override),
        ]:
            self.assertEqual(
                json.loads(self.call(env, "codex", "mcp", "list", "--json")), []
            )
            self.call(env, self.exe, "named-only", kit)
            contents = rules.read_bytes()
            self.call(env, self.exe, "named-only")
            self.assertEqual(rules.read_bytes(), contents)
            self.assertEqual(contents.count(b"chat-bridge-coordination:start"), 1)
            self.assertTrue(
                contents.startswith(
                    rules.with_suffix(".md.before-chat-bridge").read_bytes()
                )
            )
            entries = json.loads(self.call(env, "codex", "mcp", "list", "--json"))
            self.assertEqual([e["name"] for e in entries], ["chat-bridge"])
            # Index one synthetic ID using only the generated client and the legacy API.
            folder = Path(env["USERPROFILE"]) / ".chat-bridge/client"
            for name in ["watch.py", "board.py", "chat.py"]:
                shutil.copyfile(LEGACY / name, folder / name)
            self.call(
                env,
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import os,sys;sys.path.insert(0,sys.argv[1]);import watch;"
                "t=os.environ['CODEX_THREAD_ID'];watch.sync({watch.route(t):t})",
                folder,
            )

        def action(env, op, project):
            helper = (
                Path(env["USERPROFILE"]) / ".chat-bridge/coordination/bridge-setup.exe"
            )
            return json.loads(self.call(env, helper, op, project))

        a = action(self.first, "join", "team")
        self.assertEqual(a["peers"], [])
        b = action(self.second, "join", "team")
        self.assertEqual(b["peers"][0]["address"], a["local"])
        self.assertEqual(
            action(self.first, "peers", "team")["peers"][0]["address"], b["local"]
        )
        self.assertEqual(action(self.first, "peers", "bridge")["peers"], [])
        self.call(self.first, self.exe, "named-only", self.zip2, ok=False)
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(self.home / "test.db")) as conn:
            for table in ("events", "mail", "claims"):
                self.assertEqual(
                    conn.execute("select count(*) from " + table).fetchone()[0], 0
                )

    def test_legacy_registration_kept(self):
        folder = self.home / "first/.chat-bridge/client"
        with zipfile.ZipFile(self.zip) as kit:
            kit.extractall(folder)
        self.assertEqual(
            json.loads(self.call(self.first, "codex", "mcp", "list", "--json")), []
        )
        self.call(
            self.first,
            "codex",
            "mcp",
            "add",
            "chat-bridge",
            "--",
            sys.executable,
            folder / "mcp_bridge.py",
        )
        path = self.home / "first/.codex/config.toml"
        before = path.read_bytes()
        self.call(self.first, self.exe, "named-only")
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
