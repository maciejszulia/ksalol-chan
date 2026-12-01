"""Lokalne archiwum wiadomosci (SQLite) - pelna historia kanalow jako dlugi kontekst dla ksalol-samy.

Pisza do niego: archive.py (jednorazowe sciagniecie historii) i bot.py (kazda nowa wiadomosc na zywo).
"""

import sqlite3
from pathlib import Path

DB_FILE = Path(__file__).resolve().parent / 'history.db'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,      -- snowflake Discorda (rosnie z czasem)
    channel_id INTEGER NOT NULL,
    guild_id INTEGER,
    author_id INTEGER,
    author_name TEXT,            -- username
    author_display TEXT,         -- nick wyswietlany
    is_bot INTEGER,
    created REAL,                -- unix ts
    content TEXT,
    reply_to TEXT                -- nick osoby, ktorej odpowiada (jesli reply)
);
CREATE INDEX IF NOT EXISTS messages_channel ON messages(channel_id, id);
CREATE TABLE IF NOT EXISTS engagement (     -- jej wiadomosci i jak ludzie na nie zareagowali
    id INTEGER PRIMARY KEY, channel_id INTEGER, created REAL, content TEXT,
    reactions INTEGER DEFAULT 0, replies INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS archived (channel_id INTEGER PRIMARY KEY);  -- kanaly sciagniete do samego poczatku
-- Pelnotekstowy indeks calej historii (pamiec dalekosiezna: przypominanie starych rozmow pasujacych do tematu).
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content='messages', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS messages_vocab USING fts5vocab(messages_fts, 'row');
CREATE TRIGGER IF NOT EXISTS messages_fts_insert AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
'''


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_FILE, timeout=30)
    db.execute('PRAGMA journal_mode=WAL')
    fresh_index = not db.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone()
    db.executescript(SCHEMA)
    if fresh_index:  # pierwszy raz: indeks dla calej juz zapisanej historii
        db.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
        db.commit()
    return db


COLS = 'id, author_name, author_display, is_bot, created, content, reply_to, author_id, channel_id'


def recall(db: sqlite3.Connection, words: list[str], before_id: int, hits: int = 12,
           around: int = 2) -> list[list[tuple]]:
    """Stare rozmowy (sprzed before_id) pasujace do rdzeni slow (od najwazniejszych): najpierw te, gdzie padaja dwa
    najwazniejsze naraz, potem dowolne - kazda z kilkoma wiadomosciami wokol."""
    terms = [w for w in words if w.isalnum()]
    if not terms:
        return []
    queries = ([f'"{terms[0]}"* AND "{terms[1]}"*'] if len(terms) > 1 else []) + [' OR '.join(f'"{w}"*' for w in terms)]
    found = []
    for query in queries:
        try:
            found += db.execute('SELECT m.id, m.channel_id FROM messages_fts f JOIN messages m ON m.id = f.rowid '
                                'WHERE messages_fts MATCH ? AND f.rowid < ? AND m.is_bot = 0 AND length(m.content) > 12 '
                                'ORDER BY bm25(messages_fts) LIMIT ?', (query, before_id, hits * 3)).fetchall()
        except sqlite3.OperationalError:
            pass
    out, seen = [], set()
    for mid, ch in found:
        if mid in seen:
            continue
        ctx = db.execute(f'SELECT * FROM (SELECT {COLS} FROM messages WHERE channel_id=? AND id<=? ORDER BY id DESC '
                         f'LIMIT ?) UNION SELECT {COLS} FROM (SELECT {COLS} FROM messages WHERE channel_id=? AND id>? '
                         f'ORDER BY id LIMIT ?) ORDER BY id', (ch, mid, around + 1, ch, mid, around)).fetchall()
        if seen.intersection(r[0] for r in ctx):
            continue
        seen.update(r[0] for r in ctx)
        out.append(ctx)
        if len(out) >= hits:
            break
    return sorted(out, key=lambda c: c[0][0])


def stem(word: str) -> str:
    """Prymitywny rdzen do polskiej odmiany: "grzybobraniem" -> "grzybobranie" (szukane potem z * na koncu)."""
    return word[:-2] if len(word) >= 7 else word[:-1] if len(word) == 6 else word


def rare_words(db: sqlite3.Connection, words: list[str], low: int = 3, high: int = 1500) -> list[str]:
    """Rdzenie slow, ktore niosa temat: sa w archiwum, ale nie w kazdej rozmowie; najrzadsze pierwsze."""
    out = []
    for w in dict.fromkeys(stem(w) for w in words):
        row = db.execute('SELECT sum(doc) FROM messages_vocab WHERE term >= ? AND term < ?', (w, w + '\U0010ffff')).fetchone()
        if row and row[0] and low <= row[0] <= high:
            out.append((row[0], w))
    return [w for _, w in sorted(out)]  # najrzadsze (najbardziej konkretne) pierwsze


def older(db: sqlite3.Connection, channel_id: int, before_id: int, budget_chars: int,
          step: int = 50, anchor: int = 2000) -> tuple[list[tuple], list[tuple]]:
    """Historia kanalu sprzed before_id, max budget_chars znakow tresci.

    Zwraca (stara, swieza): `stara` konczy sie na granicy przesuwanej co `step` wiadomosci, a zaczyna na granicy co
    `anchor` wiadomosci, wiec przez kolejne tury jej poczatek jest identyczny (prompt cache modelu go trafia);
    `swieza` to max `step` wiadomosci miedzy granica a before_id.
    """
    count = db.execute('SELECT COUNT(*) FROM messages WHERE channel_id=? AND id<?', (channel_id, before_id)).fetchone()[0]
    cut = (count // step) * step
    row = db.execute('SELECT id FROM messages WHERE channel_id=? AND id<? ORDER BY id LIMIT 1 OFFSET ?',
                     (channel_id, before_id, cut)).fetchone()
    boundary = row[0] if row else before_id
    cols = 'id, author_name, author_display, is_bot, created, content, reply_to, author_id'
    fresh = db.execute(f'SELECT {cols} FROM messages WHERE channel_id=? AND id>=? AND id<? ORDER BY id',
                       (channel_id, boundary, before_id)).fetchall()
    old, used = [], 0
    for r in db.execute(f'SELECT {cols} FROM messages WHERE channel_id=? AND id<? ORDER BY id DESC',
                        (channel_id, boundary)):
        used += len(r[5] or '') + 30
        if used > budget_chars:
            break
        old.append(r)
    old.reverse()
    if len(old) < cut:  # nie miesci sie cala historia: poczatek tez skacze co `anchor` wiadomosci (stabilny cache)
        start = cut - len(old)
        old = old[(-start) % anchor:]
    return old, fresh


def insert(db: sqlite3.Connection, rows: list[tuple]) -> int:
    """rows: (id, channel_id, guild_id, author_id, author_name, author_display, is_bot, created, content, reply_to)."""
    before = db.total_changes
    db.executemany('INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?,?,?,?,?,?)', rows)
    db.commit()
    return db.total_changes - before
