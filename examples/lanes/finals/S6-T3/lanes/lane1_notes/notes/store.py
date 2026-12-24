"""SQLite-backed storage for the notes service."""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                                 created TEXT DEFAULT CURRENT_TIMESTAMP);
"""


class Store:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def add_user(self, name):
        cur = self.db.execute("INSERT INTO users(name) VALUES (?)", (name,))
        return cur.lastrowid

    def user_id(self, name):
        row = self.db.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def add_note(self, owner_id, title, body):
        cur = self.db.execute("INSERT INTO notes(owner_id, title, body) VALUES (?, ?, ?)", (owner_id, title, body))
        return cur.lastrowid

    def get_note(self, note_id):
        row = self.db.execute("SELECT id, owner_id, title, body FROM notes WHERE id = ?", (note_id,)).fetchone()
        return dict(zip(("id", "owner_id", "title", "body"), row)) if row else None

    def search(self, owner_id, term):
        """Notes of owner_id whose title contains term."""
        pattern = "%" + term + "%"
        return [dict(zip(("id", "title"), r)) for r in self.db.execute(
            "SELECT id, title FROM notes WHERE owner_id = ? AND title LIKE ? ORDER BY id",
            (owner_id, pattern)).fetchall()]

    def recent(self, owner_id, limit=10):
        order = "created DESC, id DESC"
        sql = "SELECT id, title FROM notes WHERE owner_id = ? ORDER BY " + order + " LIMIT ?"
        return [dict(zip(("id", "title"), r)) for r in self.db.execute(sql, (owner_id, int(limit))).fetchall()]
