import io
import os
import re
import secrets
import tempfile
import unittest
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

temporary = tempfile.TemporaryDirectory()
os.environ["SCHOOL_DATA"] = temporary.name
from app import MOSCOW, app, connect


def post(client, path, **fields):
    with client.session_transaction() as state:
        fields["csrf"] = state["csrf"]
    return client.post(path, data=fields)


class PortalTest(unittest.TestCase):
    def test_isolation_and_rotation(self):
        app.testing = True
        password = secrets.token_hex(16)
        with connect() as db:
            db.execute("INSERT INTO settings VALUES ('password', ?)", (generate_password_hash(password),))
        admin, first, second = [app.test_client() for _ in range(3)]
        for client in (admin, first, second):
            self.assertNotIn("PDF для доски", client.get("/profile").text)
            self.assertEqual(client.get("/teacher/pdf").status_code, 403)
            self.assertEqual(client.get("/pdf_to_board.py").status_code, 404)
        post(admin, "/profile", role="teacher", credential=password)
        self.assertIn("PDF для доски", admin.get("/teacher").text)
        with admin.get("/teacher/converter") as response:
            self.assertEqual(response.status_code, 200)
        students = []
        for name, client in [("Ученик А", first), ("Ученик Б", second)]:
            issued = post(admin, "/teacher/students", name=name)
            token = re.search(r'id="access" readonly value="([^"]+)"', issued.text)[1]
            students.append(token)
            post(client, "/profile", credential=token)
        now = datetime.now(MOSCOW)
        for days, subject in ((0, "Алгебра"), (7, "Геометрия")):
            post(admin, "/students/1/lesson", subject=subject,
                 start=(now + timedelta(days=days)).strftime("%Y-%m-%dT16:30"),
                 board="https://excalidraw.com/#room=example,key")
        page = first.get("/students/1").text
        self.assertIn("Алгебра", page)
        self.assertNotIn("Геометрия", page)
        self.assertIn("Геометрия", first.get("/students/1?week=1").text)
        self.assertNotIn("PDF для доски", page)
        self.assertNotIn(students[0], admin.get("/students/1").text)
        self.assertNotIn("Алгебра", second.get("/students/2").text)
        self.assertEqual(first.get("/teacher/converter").status_code, 403)
        self.assertEqual(first.post("/students/1/chat", data={"text": "test"}).status_code, 403)
        for index, kind in enumerate(("Домашняя работа", "Классная работа"), 1):
            post(admin, "/students/1/files", kind=kind, file=(io.BytesIO(b"PDF"), "Урок.pdf"))
            self.assertEqual(first.get(f"/students/1/files/{index}").data, b"PDF")
            self.assertEqual(second.get(f"/students/2/files/{index}").status_code, 404)
        self.assertEqual(post(first, "/students/1/files").status_code, 403)
        post(first, "/students/1/chat", text="Вопрос")
        post(admin, "/students/1/chat", text="Ответ")
        self.assertEqual([m["body"] for m in first.get("/students/1/chat").json], ["Вопрос", "Ответ"])
        for path in ("/students/1", "/students/1/chat", "/students/1/files/1"):
            self.assertEqual(second.get(path).status_code, 403)
        self.assertEqual(post(second, "/students/1/chat", text="нет").status_code, 403)
        post(admin, "/teacher/students/1/rotate")
        self.assertEqual(first.get("/students/1").status_code, 302)
        self.assertEqual(first.get("/students/1").status_code, 403)
        first.get("/profile")
        self.assertIn("Проверьте", post(first, "/profile", credential=students[0]).text)


if __name__ == "__main__":
    unittest.main()
