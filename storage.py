"""SQLite storage. The unique key is what detects duplicates."""
import hashlib
import json
import sqlite3
from contextlib import closing


def dedup_key(lead):
    parts = [lead["phone"], lead["email"].casefold(), lead["product"].casefold()]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class Storage:
    def __init__(self, path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            # Left over from a crash in the middle of sending: allow a retry.
            # A rare repeated message is better than a lost lead.
            db.execute("DELETE FROM leads WHERE status = 'pending'")

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def reserve(self, lead):
        """Claim the lead before sending. Return its id, or None for a duplicate."""
        try:
            with closing(self._connect()) as db, db:
                return db.execute(
                    "INSERT INTO leads (dedup_key, status, payload) VALUES (?, 'pending', ?)",
                    (dedup_key(lead), json.dumps(lead, ensure_ascii=False)),
                ).lastrowid
        except sqlite3.IntegrityError:
            return None

    def confirm(self, lead_id):
        with closing(self._connect()) as db, db:
            db.execute("UPDATE leads SET status = 'sent' WHERE id = ?", (lead_id,))

    def release(self, lead_id):
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
