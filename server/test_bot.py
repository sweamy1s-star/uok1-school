import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

temporary = tempfile.TemporaryDirectory()
os.environ["SCHOOL_DATA"] = temporary.name
from app import app, connect, initialize, MOSCOW, vk_bot as bot


class Messenger:
    owner = 42

    def __init__(self):
        self.sent = []
        self.inbox = []

    def history(self):
        return self.inbox

    def send(self, messages, key):
        self.sent.extend(messages)


class BotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        db_location = patch("app.DATA", folder)
        db_location.start()
        self.addCleanup(db_location.stop)
        initialize()
        bot_location = patch.multiple(
            bot, HOME=folder, CONFIG=folder/"vk.json", STATUS=folder/"status.json",
            PORTAL=folder/"portal.sqlite")
        bot_location.start()
        self.addCleanup(bot_location.stop)
        app.testing = True
        self.client = app.test_client()
        self.db = bot.database(":memory:")
        self.addCleanup(self.db.close)
        self.vk = Messenger()

    def test_calendar_changes_and_access(self):
        now = datetime.now(MOSCOW).replace(hour=7, minute=59, second=0, microsecond=0)
        with connect() as db:
            sid = db.execute("INSERT INTO students(name,token) VALUES('Анна','private')").lastrowid
        with self.client.session_transaction() as session:
            session.update(role="student", id=sid, version="private", csrf="test")
        self.assertEqual(self.client.get("/teacher/bot").status_code, 403)
        self.assertEqual(self.client.post("/teacher/bot", data={"csrf":"test"}).status_code, 403)
        with self.client.session_transaction() as session:
            session.update(role="teacher")
        for day in [now, now + timedelta(days=1)]:
            self.client.post(f"/students/{sid}/lesson", data={
                "csrf":"test", "subject":"Алгебра", "start":day.strftime("%Y-%m-%dT15:00"),
                "board":"https://excalidraw.com/#room=abcd,xyz",
            })
        self.vk.inbox = [dict(conversation_message_id=1, from_id=98, peer_id=98, text="сегодня")]
        bot.tick(self.db, self.vk, now)
        self.assertEqual(self.vk.sent, [])
        now += timedelta(minutes=1)
        bot.tick(self.db, self.vk, now)
        bot.tick(self.db, self.vk, now)
        self.assertEqual(len(self.vk.sent), 1)
        for text in ["Анна", f"S{sid:04d}", "15:00", "Алгебра", "meet.jit.si/", "excalidraw.com/#room=abcd,xyz"]:
            self.assertIn(text, self.vk.sent[0])
        self.assertNotIn("private", self.vk.sent[0])
        with connect() as db:
            db.execute("DELETE FROM lessons WHERE student=? AND start LIKE ?", (sid, now.strftime("%Y-%m-%d")+'%'))
        bot.tick(self.db, self.vk, now)
        self.assertIn("отменены", self.vk.sent[-1])
        self.vk.inbox.append(dict(conversation_message_id=2, from_id=42, peer_id=42, text="завтра"))
        bot.tick(self.db, self.vk, now)
        self.assertIn((now+timedelta(days=1)).strftime("%d.%m.%Y"), self.vk.sent[-1])
        self.assertEqual(len(self.vk.sent), 3)

    def test_pairing(self):
        with self.client.session_transaction() as session:
            session.update(role="teacher", csrf="test")
        page = self.client.get("/teacher/bot")
        challenge = re.search('id="pairing" readonly value="([^"]+)"', page.text)[1]
        msg = dict(from_id=42, peer_id=42, text=challenge, conversation_message_id=5)
        peer = dict(type="chat", id=42)
        conversations = {"items":[dict(conversation=dict(peer=peer), last_message=msg)]}
        data = {"csrf":"test", "token":"sensitive-token"}
        with patch.object(bot, "request_vk", side_effect=[conversations]) as api:
            self.client.post("/teacher/bot", data=data)
            self.assertFalse(bot.CONFIG.exists())
            peer["type"] = "user"
            api.side_effect = [conversations, {"items":[msg]}, 123]
            result = self.client.post("/teacher/bot", data=data, follow_redirects=True)
            self.assertTrue(bot.CONFIG.exists())
            self.assertEqual(bot.CONFIG.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("sensitive-token", result.text)
            self.assertEqual(api.call_args.kwargs["peer_id"], 42)
        self.client.post("/teacher/bot", data={"csrf":"test", "action":"disconnect"})
        self.assertFalse(bot.CONFIG.exists())


if __name__ == "__main__":
    unittest.main()
