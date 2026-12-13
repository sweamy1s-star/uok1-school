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
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
from zoneinfo import ZoneInfo

HOME = Path.home() / ".local/share/uok1-school"
MOSCOW = ZoneInfo("Europe/Moscow")
HELP = ("сегодня · завтра\n"
        "урок ГГГГ-ММ-ДД ЧЧ:ММ | Имя | ID ученика | ссылка на урок\n"
        "удалить ГГГГ-ММ-ДД ЧЧ:ММ | ID ученика\nВремя московское.")


def links(url):
    parts = urlsplit(url)
    if (parts.scheme, parts.netloc, parts.path) != (
            "https", "sweamy1s-star.github.io", "/uok1-school/"):
        raise ValueError
    params = parse_qs(parts.fragment, strict_parsing=True)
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


def agenda(db, day):
    rows = db.execute("SELECT * FROM lessons WHERE substr(start,1,10)=? ORDER BY start,student",
                      (day.isoformat(),))
    result = []
    for start, name, student_id, room, board in rows:
        board_url = "https://excalidraw.com/#room=" + board if board else "не указана"
        result.append(f"📚 {day:%d.%m.%Y} · {start[11:]} МСК\n"
                      f"Ученик: {name}\nID: {student_id}\n"
                      f"Конференция: https://meet.jit.si/{room}\nДоска: {board_url}")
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


class VK:
    def __init__(self, owner, token):
        if not 0 < owner < 2_000_000_000 or not token:
            raise ValueError("Нужны числовой ID личной страницы и ключ сообщества.")
        self.owner = owner
        self.token = token

    def api(self, method, **params):
        body = urlencode(dict(params, peer_id=self.owner, access_token=self.token, v="5.199"))
        with urlopen(f"https://api.vk.com/method/messages.{method}", body.encode(), timeout=20) as res:
            data = json.load(res)
        if "error" in data:
            raise RuntimeError(f"Ошибка ВК {data['error']['error_code']} в messages.{method}")
        return data["response"]

    def history(self):
        return self.api("getHistory", count=100)["items"]

    def send(self, messages, key):
        for index, message in enumerate(messages):
            digest = hashlib.sha256(f"{key}:{index}".encode()).digest()
            random_id = int.from_bytes(digest[:4], "big") % 2147483647 or 1
            self.api("send", message=message, random_id=random_id, dont_parse_links=1,
                     disable_mentions=1)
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
    if now.hour >= 8 and state.get("daily") != today.isoformat():
        with db:
            messages = agenda(db, today)
            if messages:
                vk.send(messages, f"daily:{today}")
                db.execute("INSERT OR REPLACE INTO state VALUES ('daily',?)", (today.isoformat(),))


def setup():
    vk = VK(int(input("Ваш числовой ID ВК: ")), getpass.getpass("Ключ сообщества ВК: ").strip())
    history = vk.history()
    if not any(m["from_id"] == vk.owner and not m.get("out") for m in history):
        raise ValueError("Сначала напишите со своей страницы сообщение сообществу.")
    config = HOME / "vk.json"
    if config.exists() and json.loads(config.read_text())["owner"] != vk.owner:
        raise ValueError("Для другого получателя используйте отдельную учётную запись Linux.")
    with database(HOME / "schedule.sqlite") as db:
        cursor = max(m["conversation_message_id"] for m in history)
        db.execute("INSERT OR REPLACE INTO state VALUES ('cursor',?)", (str(cursor),))
    config.write_text(json.dumps({"owner": vk.owner, "token": vk.token}))
    config.chmod(0o600)
    print("Ключ проверен. Теперь запустите run или install.")


def install():
    unit = Path.home() / ".config/systemd/user/uok1-school.service"
    if not (HOME / "vk.json").exists():
        raise ValueError("Сначала выполните setup.")
    unit.parent.mkdir(parents=True, exist_ok=True)
    script = str(Path(__file__).resolve()).replace("%", "%%")
    unit.write_text(f"""[Unit]
Description=uok1 school VK schedule
[Service]
ExecStart=/usr/bin/python3 "{script}" run
Restart=on-failure
RestartSec=60
UMask=0077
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
    vk = VK(**json.loads((HOME / "vk.json").read_text()))
    db = database(HOME / "schedule.sqlite")
    while True:
        try:
            tick(db, vk, datetime.now(MOSCOW))
        except (URLError, TimeoutError, RuntimeError, json.JSONDecodeError) as error:
            print(str(error) if isinstance(error, RuntimeError) else "ВК недоступен. Повтор через минуту.",
                  file=sys.stderr, flush=True)
            time.sleep(60)
        else:
            time.sleep(15)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
