"""Regression checks for claims, retention and input validation."""

import tempfile
import unittest
from pathlib import Path

import server


class BoardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        server.DB = str(Path(temp.name) / "board.db")
        server.initialize()

    def test_conflict(self):
        data = {"action": "claim", "task": "owner"}
        self.assertEqual(server.post("owner", data)[0], 201)
        self.assertEqual(server.post("peer", data)[0], 409)
        data["action"] = "done"
        self.assertEqual(server.post("peer", data)[0], 409)
        self.assertEqual(server.board(1)["claims"], {"owner": "owner"})
        self.assertEqual(server.post("owner", data)[0], 201)
        self.assertEqual(server.board(1)["claims"], {})
        self.assertEqual(len(server.board(1)["events"]), 1)

    def test_validation(self):
        for body in (
            [],
            {},
            {"action": "note", "task": "x", "message": "x" * 2001},
            {"action": "run", "task": "owner"},
            {"action": "claim", "task": "../test"},
        ):
            self.assertEqual(server.post("owner", body)[0], 400)

    def test_retention(self):
        old = server.MAX_MESSAGES
        self.addCleanup(setattr, server, "MAX_MESSAGES", old)
        server.MAX_MESSAGES = 2
        for i in range(4):
            server.post("peer", {"action": "note", "task": "test", "message": str(i)})
        self.assertEqual([e["id"] for e in server.board(0)["events"]], [3, 4])


if __name__ == "__main__":
    unittest.main()
