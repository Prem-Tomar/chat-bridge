"""Local routing tests. Never invoke Codex or contact real conversations."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chat
import messaging
import server
import watch


class LinkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(setattr, server, "DB", server.DB)
        server.DB = str(Path(temp.name) / "board.db")
        server.initialize()
        self.thread = "11111111-1111-1111-1111-111111111111"
        self.route = chat.route(self.thread)
        self.tokens = {self.route: "a" * 64}

    def test_private_routes_and_pending(self):
        def sync(device):
            return messaging.sync_routes(server.DB, device, self.tokens)[1]

        self.assertEqual(sync("one")["conflicts"], [])
        self.assertEqual(sync("two")["conflicts"], [self.route])

        def send(action, **kw):
            return messaging.dispatch(
                server.DB, "two", dict(action=action, chat="alex", token="b" * 64, **kw)
            )

        send("register")
        self.assertEqual(len(send("directory")[1]["chats"]), 1)
        mid = send("send", to=chat.address(chat.PREFIX + self.thread), message="hello")[1]["id"]
        self.assertEqual(sync("two")["pending"], {})
        self.assertEqual(sync("one")["pending"], {self.route: mid})
        self.assertIsNone(send("status", id=mid)[1]["recipients"][0]["delivered"])
        self.assertNotIn(self.thread, repr(sync("one")))
        with self.assertRaises(ValueError):
            chat.address(chat.PREFIX + "--last")

    def test_only_local_thread_argument(self):
        with patch("watch.subprocess.run") as run:
            with self.assertRaises(ValueError):
                watch.notify("--last")
            run.assert_not_called()
            watch.notify(self.thread)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[-2], self.thread)
            self.assertIn("read-only", cmd)
            self.assertNotIn("--last", cmd)

    def test_closed_desktop(self):
        with (
            patch("watch.ENABLED") as enabled,
            patch("watch.desktop_open", return_value=False),
            patch("watch.lock"),
            patch("watch.write_state"),
            patch("watch.notify") as wake,
            patch("watch.sync") as sync,
        ):
            enabled.exists.return_value = True
            watch.listen()
            sync.assert_not_called()
            wake.assert_not_called()

    def test_capacity_does_not_drop_queued_mail(self):
        def do(who, action, **extra):
            return messaging.dispatch(
                server.DB, "pc", dict(chat=who, action=action, token="c" * 64, **extra)
            )

        do("one", "register")
        do("two", "register")
        with patch("messaging.MAX_MAIL", 1):
            first = do("one", "send", to="@pc/two", message="first")[1]["id"]
            self.assertEqual(do("one", "send", to="@pc/two", message="second")[0], 409)
            self.assertEqual(do("two", "inbox")[1]["messages"][0]["id"], first)
            do("two", "ack", id=first)
            self.assertEqual(do("one", "send", to="@pc/two", message="second")[0], 201)

    def test_deferred_wake_is_local_and_only_for_unread_mail(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("watch.ENABLED") as enabled,
            patch("watch.desktop_open", return_value=True),
            patch("watch.local_threads", return_value={self.route: self.thread}),
            patch("watch.sync") as sync,
            patch("watch.DEFERRED", Path(d) / "deferred.json"),
        ):
            enabled.exists.return_value = True
            watch.DEFERRED.write_text(json.dumps({self.route: 42}))
            sync.return_value = ({self.route: 42}, 0)
            self.assertEqual(
                watch.deferred_notifications(), [{"thread_id": self.thread, "through": 42}]
            )
            sync.return_value = ({}, 0)
            self.assertEqual(watch.deferred_notifications(), [])
