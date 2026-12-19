"""SQLite outbox and worker journal. Only the control thread writes this database."""
import sqlite3

from .config import canonical


class Spool:
    def __init__(self, path, limit):
        self.db = sqlite3.connect(path)
        self.limit = limit
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS queue (id TEXT PRIMARY KEY, document TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS active (slot INTEGER PRIMARY KEY CHECK(slot=1), document TEXT);
            CREATE TABLE IF NOT EXISTS acknowledgments (
                id TEXT PRIMARY KEY, document TEXT NOT NULL, seen_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)
        self.db.execute("DELETE FROM acknowledgments WHERE seen_at < datetime('now', '-2 days')")
        self.db.commit()

    def available(self):
        return self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0] < self.limit - 10

    def set_active(self, document):
        if document is None:
            self.db.execute("DELETE FROM active")
        else:
            self.db.execute("INSERT OR REPLACE INTO active VALUES (1, ?)", (canonical(document),))

    def enqueue(self, event):
        self.db.execute("INSERT OR IGNORE INTO queue VALUES (?,?)", (event["event_id"], canonical(event)))

    def acknowledge(self, command_id, event):
        self.db.execute("INSERT OR REPLACE INTO acknowledgments(id,document) VALUES (?,?)",
                        (command_id, canonical(event)))
        self.enqueue(event)

    def acknowledgment(self, command_id):
        row = self.db.execute("SELECT document FROM acknowledgments WHERE id=?", (command_id,)).fetchone()
        return row[0] if row else None

    def remove(self, event_id):
        with self.db:
            self.db.execute("DELETE FROM queue WHERE id=?", (event_id,))
