#!/usr/bin/env python3
"""Личный бот расписания для сообщений сообщества ВК."""

import argparse
import getpass
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
from zoneinfo import ZoneInfo

HOME = Path.home() / ".local/share/uok1-school"
PORTAL = Path(os.environ.get("SCHOOL_DATA", HOME / "portal")) / "portal.sqlite"
CONFIG = HOME / "vk.json"
STATUS = HOME / "vk-status.json"
MOSCOW = ZoneInfo("Europe/Moscow")
HELP = ("сегодня · завтра · помощь\n"
        "Занятия из кабинета обновляются автоматически.\n"
        "урок ГГГГ-ММ-ДД ЧЧ:ММ | Имя | Номер ученика | #room=…&board=…\n"
        "удалить ГГГГ-ММ-ДД ЧЧ:ММ | ID ученика\nВремя московское.")


def links(url):
    parts = urlsplit(url)
    if not url.startswith("#") and parts.scheme != "https":
        raise ValueError
    params = parse_qs(parts.fragment.replace("&amp;", "&"), strict_parsing=True)
    room = params.get("room", [""])[0]
    board = params.get("board", [""])[0]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", room):
        raise ValueError
    if board and not re.fullmatch(r"[a-zA-Z0-9_-]{1,200},[a-zA-Z0-9_-]{1,200}", board):
        raise ValueError
    return room, board


def database(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS lessons (
          start TEXT, student TEXT, student_id TEXT, room TEXT, board TEXT,
          PRIMARY KEY (start, student_id)
        );
        CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
    """)
    return db


def day_rows(db, day):
    """Keep manual entries, but let the teacher's calendar win on duplicates."""
    date = day.isoformat()
    rows = {(start, sid): (name, room, board, "") for start, name, sid, room, board in
            db.execute("SELECT * FROM lessons WHERE substr(start,1,10)=?", (date,))}
    if PORTAL.is_file():
        with closing(sqlite3.connect(PORTAL.resolve().as_uri() + "?mode=ro", uri=True)) as portal:
            for start, sid, name, room, board, subject in portal.execute("""
                SELECT l.start, s.id, s.name, l.room, l.board, l.subject
                FROM lessons l JOIN students s ON s.id=l.student
                WHERE l.start>=? AND l.start<?
            """, (date, (day + timedelta(days=1)).isoformat())):
                rows[start, f"S{sid:04d}"] = (name, room, board, subject)
    return rows


def agenda(db, day):
    result = []
    for (start, student_id), (name, room, board, subject) in sorted(day_rows(db, day).items()):
        board_url = "https://excalidraw.com/#room=" + board if board else "не указана"
        title = f"Тема: {subject}\n" if subject else ""
        result.append(f"📚 {day:%d.%m.%Y} · {start[11:]} МСК\n"
                      f"Ученик: {name}\nID: {student_id}\n"
                      f"{title}Конференция: https://meet.jit.si/{room}\nДоска: {board_url}")
    return result


def command(db, text, today):
    action, _, rest = text.strip().partition(" ")
    action = action.lower().lstrip("/")
    if action in ("сегодня", "завтра"):
        day = today + timedelta(days=int(action == "завтра"))
        return agenda(db, day) or [f"На {day:%d.%m.%Y} уроков нет."]
    if action not in ("урок", "удалить"):
        return [HELP]
    try:
        fields = [part.strip() for part in rest.split("|")]
        start = datetime.strptime(fields[0], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")
        if action == "удалить":
            _, student_id = fields
            if day_rows(db, datetime.fromisoformat(start).date()).get((start, student_id), ("",))[-1]:
                return ["Измените занятие в кабинете преподавателя."]
            deleted = db.execute("DELETE FROM lessons WHERE start=? AND student_id=?",
                                 (start, student_id)).rowcount
            return ["Урок удалён." if deleted else "Урок не найден."]
        _, name, student_id, url = fields
        if any(not value or len(value) > 64 or not value.isprintable() for value in (name, student_id)):
            raise ValueError
        room, board = links(url)
        db.execute("INSERT OR REPLACE INTO lessons VALUES (?,?,?,?,?)",
                   (start, name, student_id, room, board))
        return [f"Сохранено: {name} · ID {student_id} · {start} МСК."]
    except ValueError:
        return ["Проверьте дату, поля и приглашение с сайта.\n" + HELP]


def request_vk(token, method, **params):
    body = urlencode(dict(params, access_token=token, v="5.199"))
    with urlopen(f"https://api.vk.com/method/messages.{method}", body.encode(), timeout=15) as res:
        data = json.load(res)
    if "error" in data:
        code = data["error"]["error_code"]
        if code in (5, 7, 27, 15):
            raise RuntimeError(f"ВК отклонил ключ или права доступа (код {code}). Проверьте право «Сообщения».")
        raise RuntimeError(f"Ошибка ВК {code} в messages.{method}")
    return data["response"]


def write_private(path, data):
    HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=HOME, delete=False) as temp:
        json.dump(data, temp)
    os.replace(temp.name, path)


def pair(token, challenge):
    """Only pair the private conversation that returned the teacher's one-time code."""
    if not challenge or not token or len(token) > 1024:
        raise ValueError("Введите ключ сообщества и получите новый код.")
    conversations = request_vk(token, "getConversations", count=100)["items"]
    for item in conversations:
        peer = item["conversation"]["peer"]
        msg = item.get("last_message") or {}
        if (peer["type"] == "user" and msg.get("from_id") == peer["id"] == msg.get("peer_id")
                and not msg.get("out") and msg.get("text", "").strip() == challenge):
            vk = VK(peer["id"], token)
            configure(vk, vk.history())
            return
    raise ValueError("Не вижу код в последнем личном сообщении. Отправьте код сообществу и повторите.")


class VK:
    def __init__(self, owner, token):
        if not 0 < owner < 2_000_000_000 or not token:
            raise ValueError("Нужны числовой ID личной страницы и ключ сообщества.")
        self.owner = owner
        self.token = token

    def api(self, method, **params):
        return request_vk(self.token, method, peer_id=self.owner, **params)

    def history(self):
        return self.api("getHistory", count=100)["items"]

    def send(self, messages, key):
        for index, message in enumerate(messages):
            digest = hashlib.sha256(f"{key}:{index}".encode()).digest()
            random_id = int.from_bytes(digest[:4], "big") % 2147483647 or 1
            self.api("send", message=message, random_id=random_id, dont_parse_links=1, disable_mentions=1)
            time.sleep(0.4)


def tick(db, vk, now):
    state = dict(db.execute("SELECT key,value FROM state"))
    last = int(state.get("cursor", 0))
    today = now.date()
    for msg in sorted(vk.history(), key=lambda m: m["conversation_message_id"]):
        mid = msg["conversation_message_id"]
        if mid <= last or msg.get("out") or msg["from_id"] != vk.owner or msg["peer_id"] != vk.owner:
            continue
        with db:
            replies = command(db, msg.get("text", ""), today)
            vk.send(replies, f"reply:{mid}")
            db.execute("INSERT OR REPLACE INTO state VALUES ('cursor',?)", (str(mid),))
    if now.hour < 8:
        return
    messages = agenda(db, today)
    fingerprint = hashlib.sha256(json.dumps(messages).encode()).hexdigest()
    already_sent = state.get("daily") == today.isoformat()
    if not messages and not already_sent:
        return
    if already_sent and state.get("digest") == fingerprint:
        return
    if already_sent:
        if messages:
            messages[0] = "Расписание на сегодня изменилось.\n" + messages[0]
        else:
            messages = ["На сегодня все занятия отменены."]
    revision = int(state.get("revision", 0)) + 1
    batch = f"daily:{today}:{revision}:{fingerprint}"
    # Persist progress so reconnecting after a network error resumes the batch.
    previous_batch, _, last_index = state.get("delivered", "").rpartition(":")
    resume = int(last_index) + 1 if previous_batch == batch else 0
    for index in range(resume, len(messages)):
        key = f"{batch}:{index}"
        message = messages[index]
        vk.send([message], key)
        with db:
            db.execute("INSERT OR REPLACE INTO state VALUES ('delivered',?)", (key,))
    with db:
        db.executemany("INSERT OR REPLACE INTO state VALUES (?,?)",
                       [("daily", today.isoformat()), ("digest", fingerprint), ("revision", str(revision))])
        db.execute("DELETE FROM state WHERE key='delivered'")


def configure(vk, history):
    if not any(m["from_id"] == vk.owner and not m.get("out") for m in history):
        raise ValueError("Сначала напишите со своей страницы сообщение сообществу.")
    if CONFIG.exists() and json.loads(CONFIG.read_text())["owner"] != vk.owner:
        raise ValueError("Для другого получателя используйте отдельную учётную запись Linux.")
    HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    with closing(database(HOME / "schedule.sqlite")) as db, db:
        cursor = max(m["conversation_message_id"] for m in history)
        db.execute("INSERT OR REPLACE INTO state VALUES ('cursor',?)", (str(cursor),))
    vk.send(["Бот подключён. Расписание придёт в 08:00 МСК. Команды: сегодня, завтра, помощь."],
            f"setup:{cursor}")
    write_private(CONFIG, {"owner": vk.owner, "token": vk.token})


def setup():
    vk = VK(int(input("Ваш числовой ID ВК: ")), getpass.getpass("Ключ сообщества ВК: ").strip())
    configure(vk, vk.history())
    print("Ключ проверен. Теперь запустите run или install.")


def install():
    unit = Path.home() / ".config/systemd/user/uok1-school.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    script = str(Path(__file__).resolve()).replace("%", "%%")
    unit.write_text(f"""[Unit]
Description=uok1 school VK schedule
[Service]
ExecStart=/usr/bin/python3 "{script}" run
Restart=on-failure
RestartSec=60
UMask=0077
NoNewPrivileges=true
[Install]
WantedBy=default.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", unit.name], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "install", "run"])
    args = parser.parse_args()
    os.umask(0o077)
    HOME.mkdir(parents=True, exist_ok=True)
    HOME.chmod(0o700)
    if args.action == "setup":
        return setup()
    if args.action == "install":
        return install()
    db = database(HOME / "schedule.sqlite")
    previous = None
    while True:
        try:
            if not CONFIG.exists():
                time.sleep(5)
                continue
            vk = VK(**json.loads(CONFIG.read_text()))
            tick(db, vk, datetime.now(MOSCOW))
            status = "Подключён"
            delay = 15
        except (OSError, RuntimeError, sqlite3.Error, json.JSONDecodeError) as error:
            status = str(error) if isinstance(error, RuntimeError) else "Нет связи с ВК или базой. Повтор через минуту."
            delay = 60
        if status != previous or not STATUS.exists() or time.time()-STATUS.stat().st_mtime > 60:
            write_private(STATUS, {"message": status, "at": int(time.time())})
            previous = status
        time.sleep(delay)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
