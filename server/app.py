"""uok1's school — private teacher/student portal, served alongside the site."""
import getpass
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot import school as vk_bot

SITE = Path(__file__).resolve().parents[1] / "site"
DATA = Path(os.environ.get("SCHOOL_DATA", Path.home() / ".local/share/uok1-school/portal"))
MOSCOW = ZoneInfo("Europe/Moscow")
VIDEO = "https://meet.jit.si/"
BOARD = "https://excalidraw.com/#room="
MAX_FILE = 16 * 1024 * 1024
KINDS = ("Домашняя работа", "Классная работа")
app = Flask(__name__, static_folder=None)
os.umask(0o077)
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def connect():
    db = sqlite3.connect(DATA / "portal.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize():
    db = connect()
    with db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, token TEXT UNIQUE NOT NULL);
          CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY, student INTEGER NOT NULL
            REFERENCES students, start TEXT NOT NULL, subject TEXT NOT NULL, room TEXT NOT NULL,
            board TEXT NOT NULL, UNIQUE(student, start));
          CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, student INTEGER NOT NULL
            REFERENCES students, kind TEXT NOT NULL, name TEXT NOT NULL, body BLOB NOT NULL);
          CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, student INTEGER NOT NULL
            REFERENCES students, author TEXT NOT NULL, body TEXT NOT NULL, sent TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS chats ON messages(student,id);
          CREATE TABLE IF NOT EXISTS attempts(ip TEXT, stamp INTEGER);
        """)
        db.execute("INSERT OR IGNORE INTO settings VALUES ('key',?)", (secrets.token_hex(32),))
        secret = db.execute("SELECT value FROM settings WHERE key='key'").fetchone()[0]
    db.close()
    return secret


app.config.update(
    SECRET_KEY=initialize(), SESSION_COOKIE_NAME="school_session",
    SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.getenv("SCHOOL_HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7), SESSION_REFRESH_EACH_REQUEST=False,
    MAX_CONTENT_LENGTH=MAX_FILE + 65536,
)


@app.before_request
def prepare():
    if request.endpoint in ("home", "asset", "favicon"):
        return
    g.db = connect()
    if request.method == "POST":
        if not session.get("csrf") or not secrets.compare_digest(
                session["csrf"].encode(), request.form.get("csrf", "").encode()):
            abort(403)
    session.setdefault("csrf", secrets.token_hex(24))
    g.admin = session.get("role") == "teacher"
    g.student = None
    if session.get("role") == "student":
        g.student = g.db.execute("SELECT * FROM students WHERE id=? AND token=?",
                                 (session["id"], session["version"])).fetchone()
        if not g.student:
            session.clear()
            return redirect("/profile")


@app.teardown_request
def close_db(error):
    if "db" in g:
        g.db.close()


@app.errorhandler(413)
def oversized(error):
    return "Файл слишком большой. Загрузите файл до 16 МБ.", 413


@app.errorhandler(429)
def too_many(error):
    return "Слишком много попыток входа. Повторите через пять минут.", 429


@app.after_request
def headers(response):
    response.headers.update({
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'self'; "
                                   "frame-ancestors 'none'; object-src 'none'; img-src 'self' blob:",
    })
    return response


@app.get("/")
def home():
    return (SITE / "index.html").read_text().replace("<body>", '<body data-portal="enabled">', 1)


@app.get("/<filename>")
def asset(filename):
    if filename not in {"lesson.js", "vault.js", "style.css", "notebook.svg", "profile.js", "profile.css", "avatar.webp"}:
        abort(404)
    return send_from_directory(SITE, filename)


def teacher():
    if not g.admin:
        abort(403)


def authorize(sid):
    if not g.admin and (not g.student or g.student["id"] != sid):
        abort(403)
    row = g.db.execute("SELECT * FROM students WHERE id=?", (sid,)).fetchone()
    if not row:
        abort(404)
    return row


def field(key, limit):
    value = request.form.get(key, "").strip()
    if not value or len(value) > limit:
        abort(400)
    return value


def go(sid, anchor="calendar"):
    return redirect(url_for("student", sid=sid, _anchor=anchor))


@app.route("/profile", methods=["GET", "POST"])
def profile():
    if g.admin:
        return redirect("/teacher")
    if g.student:
        return go(g.student["id"])
    if request.method == "POST":
        value = field("credential", 256)
        now = int(time.time())
        with g.db:
            g.db.execute("DELETE FROM attempts WHERE stamp<?", (now-300,))
            if g.db.execute("SELECT count(*) FROM attempts WHERE ip=?",
                            (request.remote_addr,)).fetchone()[0] >= 15:
                abort(429)
            g.db.execute("INSERT INTO attempts VALUES (?,?)", (request.remote_addr, now))
        if request.form.get("role") == "teacher":
            saved = g.db.execute("SELECT value FROM settings WHERE key='password'").fetchone()
            if saved and check_password_hash(saved[0], value):
                session.clear()
                session["role"] = "teacher"
        else:
            row = g.db.execute("SELECT * FROM students WHERE token=?", (digest(value),)).fetchone()
            if row:
                session.clear()
                session.update(role="student", id=row["id"], version=row["token"])
        if session.get("role"):
            session.permanent = True
            session["csrf"] = secrets.token_hex(24)
            with g.db:
                g.db.execute("DELETE FROM attempts WHERE ip=?", (request.remote_addr,))
            return redirect("/profile")
        flash("Проверьте ID ученика или пароль преподавателя.")
    return render_template("profile.html", login=True)


@app.post("/logout")
def logout():
    session.clear()
    return redirect("/profile")


@app.get("/teacher")
def dashboard():
    teacher()
    rows = g.db.execute("SELECT id,name FROM students ORDER BY name").fetchall()
    return render_template("profile.html", students=rows)


@app.get("/teacher/pdf")
def pdf():
    teacher()
    return render_template("profile.html", pdf=True)


@app.route("/teacher/bot", methods=["GET", "POST"])
def bot_settings():
    teacher()
    now = int(time.time())
    if request.method == "POST":
        if request.form.get("action") == "disconnect":
            vk_bot.CONFIG.unlink(missing_ok=True)
            vk_bot.STATUS.unlink(missing_ok=True)
            session.pop("vk_challenge", None)
            flash("Подключение отключено. Для отзыва ключа удалите его в настройках ВК.")
            return redirect("/teacher/bot")
        challenge = session.get("vk_challenge", "")
        if not challenge or now >= session.get("vk_expires", 0):
            flash("Срок действия кода истёк. Отправьте новый код.")
        elif vk_bot.CONFIG.exists():
            flash("Сначала отключите прежнее подключение.")
        else:
            try:
                vk_bot.pair(field("token", 1024), challenge)
            except (json.JSONDecodeError, OSError, sqlite3.Error):
                flash("Не удалось подключиться к ВК. Проверьте сеть и повторите.")
            except (ValueError, RuntimeError) as error:
                flash(str(error))
            else:
                session.pop("vk_challenge", None)
                flash("Проверочное сообщение отправлено. Дождитесь его в ВК.")
        return redirect("/teacher/bot")
    connected = vk_bot.CONFIG.exists()
    status = "Ключ сохранён. Ожидаем ответ службы."
    if connected and vk_bot.STATUS.is_file():
        health = json.loads(vk_bot.STATUS.read_text())
        status = health["message"] if now-health["at"] < 150 else "Служба не отвечает. Проверьте запуск бота."
    if not connected and (not session.get("vk_challenge") or now >= session.get("vk_expires", 0)):
        session["vk_challenge"] = "старт " + secrets.token_hex(8)
        session["vk_expires"] = now + 900
    return render_template("profile.html", bot=True, connected=connected, status=status)


@app.get("/teacher/converter")
def converter():
    teacher()
    return send_from_directory(SITE, "pdf_to_board.py", as_attachment=True)


@app.post("/teacher/students")
@app.post("/teacher/students/<int:sid>/rotate")
def issue(sid=None):
    teacher()
    token = secrets.token_urlsafe(24)
    with g.db:
        if sid is None:
            name = field("name", 64)
            if "|" in name or not name.isprintable():
                abort(400)
            sid = g.db.execute("INSERT INTO students(name,token) VALUES (?,?)",
                               (name, digest(token))).lastrowid
        else:
            authorize(sid)
            g.db.execute("UPDATE students SET token=? WHERE id=?", (digest(token), sid))
    return render_template("profile.html", issued=token, person=authorize(sid))


@app.get("/students/<int:sid>")
def student(sid):
    person = authorize(sid)
    today = datetime.now(MOSCOW).date()
    offset = request.args.get("week", 0, type=int)
    if abs(offset) > 520:
        abort(400)
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    end = monday + timedelta(days=7)
    lessons = g.db.execute("SELECT * FROM lessons WHERE student=? AND start>=? AND start<? "
                           "ORDER BY start", (sid, monday.isoformat(), end.isoformat())).fetchall()
    files = g.db.execute("SELECT id,kind,name FROM files WHERE student=? ORDER BY id DESC", (sid,))
    return render_template("profile.html", person=person, monday=monday, sunday=end-timedelta(days=1),
                           offset=offset, lessons=lessons, files=files.fetchall(), kinds=KINDS,
                           video=VIDEO, board=BOARD)


@app.post("/students/<int:sid>/lesson")
def lesson(sid):
    teacher()
    authorize(sid)
    try:
        start = datetime.strptime(field("start", 16), "%Y-%m-%dT%H:%M")
    except ValueError:
        abort(400)
    now = datetime.now(MOSCOW).date()
    offset = ((start.date() - now).days + now.weekday()) // 7
    if abs(offset) > 520:
        abort(400)
    board = request.form.get("board", "").strip()
    if board and not re.fullmatch(re.escape(BOARD) + r"[\w-]{1,200},[\w-]{1,200}", board, re.ASCII):
        flash("Вставьте ссылку совместной сессии Excalidraw с #room= или оставьте поле пустым.")
        return go(sid)
    room = request.form.get("room", "").strip() or VIDEO + "uok1-school-" + secrets.token_hex(16)
    if not re.fullmatch(re.escape(VIDEO) + r"[\w-]{1,160}", room, re.ASCII):
        flash("Проверьте ссылку на комнату meet.jit.si.")
        return go(sid)
    try:
        with g.db:
            g.db.execute("INSERT INTO lessons(student,start,subject,room,board) VALUES(?,?,?,?,?)",
                         (sid, start.strftime("%Y-%m-%d %H:%M"), field("subject", 100),
                          room[len(VIDEO):], board[len(BOARD):]))
    except sqlite3.IntegrityError:
        flash("На это время уже назначен урок.")
    return redirect(url_for("student", sid=sid, week=offset))


@app.post("/students/<int:sid>/files")
def upload(sid):
    teacher()
    authorize(sid)
    doc = request.files["file"]
    filename = Path(doc.filename or "").name
    kind = request.form.get("kind")
    if kind not in KINDS or not filename.isprintable() or len(filename) > 180 or \
            Path(filename).suffix.lower() not in {".pdf", ".jpg", ".jpeg", ".png", ".docx", ".excalidraw"}:
        flash("Выберите PDF, PNG, JPG, DOCX или Excalidraw с коротким именем.")
        return go(sid, "work")
    body = doc.read(MAX_FILE+1)
    if not body or len(body) > MAX_FILE:
        abort(413)
    with g.db:
        g.db.execute("INSERT INTO files(student,kind,name,body) VALUES(?,?,?,?)",
                     (sid, kind, filename, body))
    return go(sid, "work")


@app.get("/students/<int:sid>/files/<int:fid>")
def download(sid, fid):
    authorize(sid)
    file = g.db.execute("SELECT name,body FROM files WHERE id=? AND student=?", (fid, sid)).fetchone()
    if not file:
        abort(404)
    return send_file(io.BytesIO(file["body"]), as_attachment=True, download_name=file["name"],
                     mimetype="application/octet-stream")


@app.post("/students/<int:sid>/remove/<kind>/<int:oid>")
def remove(sid, kind, oid):
    teacher()
    authorize(sid)
    if kind not in {"files", "lessons"}:
        abort(404)
    with g.db:
        g.db.execute(f"DELETE FROM {kind} WHERE id=? AND student=?", (oid, sid))
    return go(sid, "work" if kind == "files" else "calendar")


@app.route("/students/<int:sid>/chat", methods=["GET", "POST"])
def chat(sid):
    authorize(sid)
    if request.method == "POST":
        with g.db:
            g.db.execute("INSERT INTO messages(student,author,body,sent) VALUES (?,?,?,?)",
                         (sid, session["role"], field("text", 2000),
                          datetime.now(MOSCOW).strftime("%d.%m.%Y %H:%M")))
    after = request.args.get("after", 0, type=int)
    rows = g.db.execute("SELECT id,author,body,sent FROM messages WHERE student=? AND id>? "
                        "ORDER BY id LIMIT 200", (sid, after))
    return jsonify([dict(row) for row in rows])


if __name__ == "__main__":
    if sys.argv[1:] == ["password"]:
        password = getpass.getpass("Новый пароль преподавателя (от 12 символов): ").strip()
        if not 12 <= len(password) <= 256 or password != getpass.getpass("Повторите пароль: "):
            sys.exit("Пароли не совпадают или не подходят по длине.")
        with connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('password',?)",
                       (generate_password_hash(password),))
            db.execute("UPDATE settings SET value=? WHERE key='key'", (secrets.token_hex(32),))
        print("Пароль сохранён. Перезапустите сервер.")
    else:
        from waitress import serve
        serve(app, host="127.0.0.1", port=int(os.getenv("PORT", "8787")),
              max_request_body_size=MAX_FILE+65536)
