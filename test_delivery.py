"""Offline acceptance tests for Chat Bridge message delivery."""

import tempfile
import unittest
from pathlib import Path

import messaging
import server

ALICE = "@laptop/alice"
BOB = "@desktop/bob"
CAROL = "@desktop/carol"
OTHER_BOB = "@laptop/bob"
TOKENS = {ALICE: "a" * 64, BOB: "b" * 64, CAROL: "c" * 64, OTHER_BOB: "d" * 64}


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(setattr, server, "DB", server.DB)
        server.DB = str(Path(temp.name) / "delivery.db")
        server.initialize()
        for address in TOKENS:
            self.request(address, "register")

    def request(self, address, action, *, denied=False, **fields):
        device, chat = address[1:].split("/")
        payload = {"chat": chat, "token": TOKENS[address], "action": action, **fields}
        code, body = messaging.dispatch(server.DB, device, payload)
        self.assertIsInstance(body, dict)
        self.assertEqual(code // 100, 4 if denied else 2, f"{address} {action}: {code} {body}")
        return body

    def inbox(self, address):
        messages = self.request(address, "inbox")["messages"]
        return [(m["id"], m["sender"], m["message"]) for m in messages]

    def receipts(self, sender, message_id):
        rows = self.request(sender, "status", id=message_id)["recipients"]
        result = {r["address"]: (r["delivered"], r["acknowledged"]) for r in rows}
        self.assertEqual(len(result), len(rows), "duplicate recipient")
        return result

    def test_token_cannot_cross_chats_or_devices(self):
        for other in (CAROL, OTHER_BOB):
            with self.subTest(other=other):
                self.request(BOB, "register", token=TOKENS[other], denied=True)
                self.request(BOB, "inbox", token=TOKENS[other], denied=True)
        self.assertEqual(self.inbox(BOB), [])

    def test_direct_delivery_and_sender_only_status(self):
        mid = self.request(ALICE, "send", to=BOB, message="private")["id"]
        for other in (ALICE, CAROL, OTHER_BOB):
            self.assertEqual(self.inbox(other), [])
        for other in (BOB, CAROL, OTHER_BOB):
            self.request(other, "status", id=mid, denied=True)
        self.assertEqual(self.receipts(ALICE, mid), {BOB: (None, None)})
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "private")])
        delivered, acknowledged = self.receipts(ALICE, mid)[BOB]
        self.assertIsNotNone(delivered)
        self.assertIsNone(acknowledged)

    def test_only_recipient_can_clear_unread_message(self):
        mid = self.request(ALICE, "send", to=BOB, message="review")["id"]
        self.request(BOB, "ack", id=mid, denied=True)
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "review")])
        for other in (ALICE, CAROL, OTHER_BOB):
            self.request(other, "ack", id=mid, denied=True)
        self.assertIsNone(self.receipts(ALICE, mid)[BOB][1])
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "review")])
        next_id = self.request(ALICE, "send", to=BOB, message="follow-up")["id"]
        self.request(BOB, "ack", id=mid)
        self.assertEqual(self.inbox(BOB), [(next_id, ALICE, "follow-up")])
        self.assertIsNotNone(self.receipts(ALICE, mid)[BOB][1])

    def test_retry_is_idempotent_per_sender(self):
        data = {"to": BOB, "message": "ready", "key": "retry-1"}
        mid = self.request(ALICE, "send", **data)["id"]
        self.assertEqual(self.request(ALICE, "send", **data)["id"], mid)
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "ready")])
        self.request(BOB, "ack", id=mid)
        self.assertEqual(self.request(ALICE, "send", **data)["id"], mid)
        self.assertEqual(self.inbox(BOB), [])
        other_id = self.request(OTHER_BOB, "send", **data)["id"]
        self.assertNotEqual(other_id, mid)
        self.assertEqual(self.inbox(BOB), [(other_id, OTHER_BOB, "ready")])

    def test_retry_key_cannot_change_message_or_destination(self):
        data = {"to": BOB, "message": "original", "key": "retry-2"}
        mid = self.request(ALICE, "send", **data)["id"]
        server.initialize()
        self.request(ALICE, "send", denied=True, **dict(data, message="changed"))
        self.request(ALICE, "send", denied=True, **dict(data, to=CAROL))
        self.assertEqual(self.request(ALICE, "send", **data)["id"], mid)
        self.assertEqual(self.inbox(CAROL), [])
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "original")])

    def test_group_membership_and_independent_acknowledgements(self):
        self.request(ALICE, "group", name="team", members=[BOB, CAROL])
        group = "#laptop/team"
        self.assertNotIn(group, self.request(OTHER_BOB, "directory")["groups"])
        members = self.request(BOB, "directory")["groups"][group]
        self.assertCountEqual(members, [ALICE, BOB, CAROL])
        self.request(OTHER_BOB, "send", to=group, message="outsider", denied=True)
        mid = self.request(BOB, "send", to=group, message="update")["id"]
        self.assertEqual(self.inbox(BOB), [])
        self.assertEqual(self.inbox(OTHER_BOB), [])
        self.request(OTHER_BOB, "ack", id=mid, denied=True)
        self.assertEqual(self.inbox(ALICE), [(mid, BOB, "update")])
        self.request(ALICE, "ack", id=mid)
        receipts = self.receipts(BOB, mid)
        self.assertEqual(set(receipts), {ALICE, CAROL})
        self.assertIsNotNone(receipts[ALICE][1])
        self.assertEqual(receipts[CAROL], (None, None))
        self.assertEqual(self.inbox(CAROL), [(mid, BOB, "update")])

    def test_offline_delivery_survives_reinitialization(self):
        def bob_online():
            chats = self.request(ALICE, "directory")["chats"]
            return {chat["address"]: chat["online"] for chat in chats}[BOB]

        self.assertTrue(bob_online())
        self.request(BOB, "offline")
        self.assertFalse(bob_online())
        mid = self.request(ALICE, "send", to=BOB, message="queued")["id"]
        server.initialize()
        self.assertFalse(bob_online())
        self.request(BOB, "register")
        self.assertTrue(bob_online())
        self.assertEqual(self.receipts(ALICE, mid), {BOB: (None, None)})
        self.assertEqual(self.inbox(BOB), [(mid, ALICE, "queued")])
        self.request(BOB, "ack", id=mid)
        server.initialize()
        self.assertEqual(self.inbox(BOB), [])
        self.assertIsNotNone(self.receipts(ALICE, mid)[BOB][1])


if __name__ == "__main__":
    unittest.main()
