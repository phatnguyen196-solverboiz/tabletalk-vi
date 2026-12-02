"""Vietnamese restaurant reservation dialogue and transactional seat inventory."""

from datetime import date, timedelta
from contextlib import closing
import re
import sqlite3
import unicodedata
import uuid


def fold(text):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
        if not unicodedata.combining(c)
    )


NUMBERS = [
    "khong",
    "mot",
    "hai",
    "ba",
    "bon",
    "nam",
    "sau",
    "bay",
    "tam",
    "chin",
    "muoi",
]


def numbers(text):
    text = text.replace("hai muoi mot", "21").replace("hai muoi", "20")
    text = re.sub(
        r"muoi (mot|hai|ba|bon|lam|sau|bay|tam|chin)\b",
        lambda m: str(10 + (5 if m[1] == "lam" else NUMBERS.index(m[1]))),
        text,
    )
    return re.sub(
        r"\b(" + "|".join(NUMBERS) + r")\b", lambda m: str(NUMBERS.index(m[0])), text
    )


def setup(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS bookings (ref TEXT PRIMARY KEY, day TEXT NOT NULL, hour INTEGER NOT NULL, size INTEGER NOT NULL)"
        )


def reserve(path, ref, slots):
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        seats = db.execute(
            "SELECT coalesce(sum(size),0) FROM bookings WHERE day=? AND hour=? AND ref<>?",
            (slots["day"], slots["hour"], ref),
        ).fetchone()[0]
        if seats + slots["size"] > 12:
            return False
        db.execute(
            "INSERT INTO bookings VALUES(?,?,?,?) ON CONFLICT(ref) DO UPDATE SET day=excluded.day,hour=excluded.hour,size=excluded.size",
            (ref, slots["day"], slots["hour"], slots["size"]),
        )
        return True


class Dialogue:
    def __init__(self, database):
        self.database = database
        self.ref = uuid.uuid4().hex[:12]
        self.slots = {}
        self.pending = False
        self.confirmed = False

    def turn(self, text, today):
        original = fold(text).strip(" .!?")
        if original in {"xac nhan", "dong y", "dung roi", "vang", "ok"}:
            if not self.pending:
                return (
                    "Bàn đã được xác nhận."
                    if self.confirmed
                    else "Bạn muốn đặt bàn ngày nào?"
                )
            if not reserve(self.database, self.ref, self.slots):
                return "Khung giờ này đã hết chỗ. Bạn chọn giờ khác nhé."
            self.pending = False
            self.confirmed = True
            return "Đã giữ bàn cho bạn. Cảm ơn bạn!"
        self.pending = False
        line = numbers(original)
        changes = {}
        if "ngay mai" in original:
            changes["day"] = (today + timedelta(days=1)).isoformat()
        elif "hom nay" in original or "toi nay" in original:
            changes["day"] = today.isoformat()
        else:
            day = re.search(r"\b(\d{4}-\d\d-\d\d)\b", line)
            if day:
                try:
                    chosen = date.fromisoformat(day[1])
                except ValueError:
                    return "Ngày này không hợp lệ. Bạn chọn lại nhé."
                if chosen < today:
                    return "Bạn chọn ngày từ hôm nay trở đi nhé."
                changes["day"] = day[1]
        hours = list(re.finditer(r"\b(\d{1,2})\s*(?:gio\b|h\b|:(\d\d)\b)", line))
        if len(hours) > 1:
            return "Bạn chọn một giờ duy nhất để đặt bàn nhé."
        hour = hours[0] if hours else None
        if hour:
            h = int(hour[1])
            if re.search(r"\b(toi|chieu)\b", line[hour.end() :]) and h < 12:
                h += 12
            if (
                h not in range(10, 22)
                or (hour[2] and hour[2] != "00")
                or re.search(r"\bgio\s+(?:ruoi|\d+\s*phut)", line)
            ):
                return (
                    "Nhà hàng nhận đặt bàn theo giờ tròn từ mười đến hai mươi mốt giờ."
                )
            changes["hour"] = h
        size = re.search(r"\b(\d+)\s*(?:nguoi|khach)\b", line)
        if size:
            if not 1 <= int(size[1]) <= 8:
                return "Bạn chọn từ một đến tám khách nhé."
            changes["size"] = int(size[1])
        if changes:
            self.slots.update(changes)
            self.confirmed = False
        for key, question in [
            ("day", "Bạn muốn đặt bàn ngày nào?"),
            ("hour", "Bạn muốn đặt lúc mấy giờ?"),
            ("size", "Bàn dành cho mấy người ạ?"),
        ]:
            if key not in self.slots:
                return question
        if not changes:
            return "Bạn muốn đổi ngày, giờ hay số khách?"
        self.pending = True
        d = date.fromisoformat(self.slots["day"])
        return f"Bàn {self.slots['size']} người, lúc {self.slots['hour']} giờ ngày {d.day} tháng {d.month}. Bạn xác nhận nhé?"
