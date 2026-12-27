"""Run checkout onboarding against isolated profiles and generated loopback credentials."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import onboard

SOURCE = Path(__file__).resolve().parent


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = self.profile("participant")

    def profile(self, name):
        folder = self.home / name
        (folder / ".codex").mkdir(parents=True)
        return dict(
            os.environ,
            HOME=str(folder),
            USERPROFILE=str(folder),
            CODEX_HOME=str(folder / ".codex"),
            BRIDGE_DATABASE=str(self.home / "test.db"),
            PYTHONDONTWRITEBYTECODE="1",
        )

    def script(self, env, name, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-B", SOURCE / name, *args],
            cwd=self.home,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        return p.stdout if ok else p.stderr

    def test_checkout_and_source_zip_never_bootstrap_an_identity(self):
        self.assertIn(
            "No complete local client",
            self.script(self.env, "onboard.py", "check", ok=False),
        )
        archive = self.home / "source.zip"
        with ZipFile(archive, "w") as kit:
            kit.writestr("client.py", "raise RuntimeError()")
        self.assertIn(
            "device kit",
            self.script(self.env, "onboard.py", "setup", "--kit", archive, ok=False),
        )
        self.assertFalse((self.home / "participant/.chat-bridge").exists())

    def test_guidance_preserves_override_and_is_idempotent(self):
        active = Path(self.env["CODEX_HOME"]) / "AGENTS.override.md"
        active.write_bytes(b"Existing rules.\r\n")
        with patch.dict(os.environ, self.env):
            onboard.guidance()
            onboard.guidance()
        self.assertTrue(active.read_bytes().startswith(b"Existing rules.\r\n"))
        self.assertEqual(active.read_bytes().count(onboard.BEGIN.encode()), 1)
        self.assertEqual(
            active.with_suffix(".md.before-chat-bridge").read_bytes(),
            b"Existing rules.\r\n",
        )
        self.assertFalse(active.with_name("AGENTS.md").exists())

    def test_existing_registration_is_not_replaced(self):
        with (
            patch("onboard.connect.register") as register,
            self.assertRaises(SystemExit),
        ):
            onboard.install(self.home, self.home, "conflict", None, None)
        register.assert_not_called()

    def test_only_requested_project_and_verified_routes(self):
        suffix = "1" * 40
        local = "@one/t-" + suffix
        other = "2" * 40
        expected = "@two/t-" + other

        def call(name, action, **fields):
            if action == "directory":
                return {
                    "address": local,
                    "chats": [
                        {"address": "@two/team-" + other},
                        {"address": "@one/team-" + suffix},
                        {"address": "@three/else-" + other},
                        {"address": "@two/team-bad"},
                    ],
                }
            if action == "presence":
                self.assertEqual(fields["to"], expected)
                return {"address": expected, "online": True}
            self.fail(f"unexpected action: {action}")

        with (
            patch.dict(os.environ, CODEX_THREAD_ID="test"),
            patch("chat.chat_call", side_effect=call),
        ):
            self.assertEqual(
                onboard.discover("team", False)["peers"],
                [{"address": expected, "online": True}],
            )

    def test_real_kit_and_isolated_install(self):
        owner = self.profile("operator")
        root = self.home / "operator/.chat-bridge"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        (self.home / "network.json").write_text(
            json.dumps({"host": "127.0.0.1", "network": "127.0.0.0/8", "port": port})
        )
        self.script(owner, "provision.py")
        self.script(owner, "kit.py", "peer")
        kit = root / "Chat-Bridge-peer.zip"
        server = subprocess.Popen(
            [sys.executable, "-I", "-B", "server.py"], cwd=root / "server", env=owner
        )
        self.addCleanup(server.wait, 10)
        self.addCleanup(server.terminate)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.05)
        # Avoid requiring Codex or package downloads for the offline suite.
        result = json.loads(
            self.script(dict(self.env, PATH=""), "onboard.py", "check", "--kit", kit)
        )
        self.assertEqual(result["device"], "peer")
        self.assertFalse(result["installed"])
        dest = self.home / "participant/.chat-bridge/client"
        self.assertFalse(dest.exists())
        with tempfile.TemporaryDirectory() as scratch:
            src = Path(scratch)
            onboard.unpack(kit, src)
            self.assertEqual(set(p.name for p in src.iterdir()), set(onboard.IDENTITY))
            with (
                patch.object(onboard, "ROOT", dest.parent),
                patch.dict(os.environ, self.env),
                patch("onboard.connect.register") as register,
                patch(
                    "onboard.registration",
                    return_value=("python", Path(sys.executable)),
                ),
            ):
                from argparse import Namespace

                onboard.install(
                    src, dest, "missing", None, Namespace(desktop=False, guidance=True)
                )
                register.assert_called_once_with(dest)
        self.assertTrue((dest.parent / "coordination/onboard.py").is_file())
        self.assertEqual(
            (dest / "chat.py").read_bytes(), (SOURCE / "chat.py").read_bytes()
        )
        result = json.loads(self.script(dict(self.env, PATH=""), "onboard.py", "check"))
        self.assertTrue(result["installed"])
        (dest / "client.crt").write_bytes(b"different identity")
        self.assertIn(
            "Existing identity",
            self.script(self.env, "onboard.py", "setup", "--kit", kit, ok=False),
        )
        self.assertEqual((dest / "client.crt").read_bytes(), b"different identity")


if __name__ == "__main__":
    unittest.main()
