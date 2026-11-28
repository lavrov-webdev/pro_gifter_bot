import secrets
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .draw import candidates


class GameError(Exception):
    """A user-facing error."""


class StaleCard(GameError):
    pass


@dataclass
class Room:
    code: str
    title: str
    budget: int | None
    owner: int
    status: str
    members: dict[int, str]
    drawn: int
    recipient: str | None


SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    code TEXT PRIMARY KEY, title TEXT NOT NULL, budget INTEGER, owner INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','drawing','done'))
);
CREATE TABLE IF NOT EXISTS members (
    room TEXT NOT NULL REFERENCES rooms(code), uid INTEGER NOT NULL,
    name TEXT NOT NULL, name_key TEXT NOT NULL,
    PRIMARY KEY(room, uid), UNIQUE(room, name_key)
);
CREATE TABLE IF NOT EXISTS choices (
    room TEXT NOT NULL, giver INTEGER NOT NULL, receiver INTEGER NOT NULL,
    PRIMARY KEY(room, giver), UNIQUE(room, receiver), CHECK(giver <> receiver),
    FOREIGN KEY(room, giver) REFERENCES members(room, uid),
    FOREIGN KEY(room, receiver) REFERENCES members(room, uid)
);
CREATE TABLE IF NOT EXISTS cards (
    token TEXT PRIMARY KEY, room TEXT NOT NULL, giver INTEGER NOT NULL, receiver INTEGER NOT NULL,
    UNIQUE(room, giver, receiver),
    FOREIGN KEY(room, giver) REFERENCES members(room, uid),
    FOREIGN KEY(room, receiver) REFERENCES members(room, uid)
);
CREATE TABLE IF NOT EXISTS keyboards (
    room TEXT NOT NULL, uid INTEGER NOT NULL, message_id INTEGER NOT NULL,
    PRIMARY KEY(room, uid, message_id), FOREIGN KEY(room, uid) REFERENCES members(room, uid)
);
"""


def label(value: str, limit: int) -> str:
    value = ' '.join(value.split())
    if not 1 <= len(value) <= limit:
        raise GameError(f'Введите от 1 до {limit} символов.')
    return value


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        try:
            db.execute('PRAGMA journal_mode = WAL')
            db.executescript(SCHEMA)
        finally:
            db.close()

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _room(db, code):
        room = db.execute('SELECT * FROM rooms WHERE code=?', (code,)).fetchone()
        if room is None:
            raise GameError('Комната не найдена. Проверьте код приглашения.')
        return room

    @staticmethod
    def _member(db, code, uid, name):
        name = label(name, 64)
        key = unicodedata.normalize('NFKC', name).casefold()
        if db.execute('SELECT 1 FROM members WHERE room=? AND name_key=?', (code, key)).fetchone():
            raise GameError('Такое имя уже есть. Уточните, как вас узнать.')
        db.execute('INSERT INTO members VALUES (?,?,?,?)', (code, uid, name, key))

    def create(self, uid, title, budget=None, name=None):
        title = label(title, 80)
        if budget is not None and not 1 <= budget <= 10**9:
            raise GameError('Введите бюджет от 1 до 1 000 000 000 рублей.')
        with self.connection(True) as db:
            while True:
                code = secrets.token_hex(5).upper()
                if not db.execute('SELECT 1 FROM rooms WHERE code=?', (code,)).fetchone():
                    break
            db.execute('INSERT INTO rooms(code,title,budget,owner) VALUES (?,?,?,?)',
                       (code, title, budget, uid))
            if name is not None:
                self._member(db, code, uid, name)
            return code

    def join(self, code, uid, name):
        with self.connection(True) as db:
            room = self._room(db, code)
            if db.execute('SELECT 1 FROM members WHERE room=? AND uid=?', (code, uid)).fetchone():
                return
            if room['status'] != 'open':
                raise GameError('Набор уже закрыт.')
            self._member(db, code, uid, name)

    def mine(self, uid):
        with self.connection() as db:
            return db.execute("""
                SELECT r.*, m.uid IS NOT NULL AS playing FROM rooms r
                LEFT JOIN members m ON r.code=m.room AND m.uid=?
                WHERE r.owner=? OR m.uid IS NOT NULL ORDER BY r.rowid DESC
            """, (uid, uid)).fetchall()

    def room(self, code, uid):
        with self.connection() as db:
            r = self._room(db, code)
            members = dict(db.execute('SELECT uid,name FROM members WHERE room=? ORDER BY rowid', (code,)))
            choices = dict(db.execute('SELECT giver,receiver FROM choices WHERE room=?', (code,)))
            return Room(code, r['title'], r['budget'], r['owner'], r['status'], members,
                        len(choices), members.get(choices.get(uid)))

    def start(self, code, uid):
        with self.connection(True) as db:
            room = self._room(db, code)
            if room['owner'] != uid:
                raise GameError('Жеребьёвку запускает организатор.')
            if room['status'] != 'open':
                raise GameError('Жеребьёвка уже началась.')
            players = [r[0] for r in db.execute('SELECT uid FROM members WHERE room=?', (code,))]
            if len(players) < 2:
                raise GameError('Для жеребьёвки нужны хотя бы два участника.')
            db.execute("UPDATE rooms SET status='drawing' WHERE code=?", (code,))
            return players

    def _available(self, db, code, uid):
        room = self._room(db, code)
        if room['status'] != 'drawing':
            raise GameError('Сейчас выбор закрыт.')
        players = {r[0] for r in db.execute('SELECT uid FROM members WHERE room=?', (code,))}
        if uid not in players:
            raise GameError('Вы не участвуете в этой комнате.')
        choices = dict(db.execute('SELECT giver,receiver FROM choices WHERE room=?', (code,)))
        return candidates(players, choices, uid)

    def cards(self, code, uid):
        with self.connection(True) as db:
            available = self._available(db, code, uid)
            existing = dict(db.execute('SELECT receiver,token FROM cards WHERE room=? AND giver=?',
                                       (code, uid)))
            for receiver in available - existing.keys():
                token = secrets.token_hex(12)
                db.execute('INSERT INTO cards VALUES (?,?,?,?)', (token, code, uid, receiver))
                existing[receiver] = token
            # Random opaque tokens give a stable shuffled order across pages and restarts.
            return sorted(existing[receiver] for receiver in available)

    def choose(self, code, uid, token):
        with self.connection(True) as db:
            card = db.execute('SELECT receiver FROM cards WHERE token=? AND room=? AND giver=?',
                              (token, code, uid)).fetchone()
            if card is None:
                raise GameError('Эта карточка вам не принадлежит.')
            saved = db.execute('SELECT receiver FROM choices WHERE room=? AND giver=?',
                               (code, uid)).fetchone()
            receiver = card[0]
            if saved:
                receiver = saved[0]
            else:
                available = self._available(db, code, uid)
                if receiver not in available:
                    raise StaleCard('Этот вариант уже недоступен. Выберите другую карточку.')
                db.execute('INSERT INTO choices VALUES (?,?,?)', (code, uid, receiver))
                db.execute("""UPDATE rooms SET status='done' WHERE code=? AND NOT EXISTS (
                    SELECT 1 FROM members m WHERE m.room=? AND NOT EXISTS (
                        SELECT 1 FROM choices c WHERE c.room=m.room AND c.giver=m.uid))""", (code, code))
            return db.execute('SELECT name FROM members WHERE room=? AND uid=?', (code, receiver)).fetchone()[0]

    def remember_keyboard(self, code, uid, message_id):
        with self.connection(True) as db:
            db.execute('INSERT OR IGNORE INTO keyboards VALUES (?,?,?)', (code, uid, message_id))

    def keyboards(self, code, uid):
        with self.connection() as db:
            return [r[0] for r in db.execute('SELECT message_id FROM keyboards WHERE room=? AND uid=?',
                                             (code, uid))]

    def forget_keyboard(self, code, uid, message_id):
        with self.connection(True) as db:
            db.execute('DELETE FROM keyboards WHERE room=? AND uid=? AND message_id=?', (code, uid, message_id))
