"""minidb: a tiny record store on Python's built-in sqlite3."""

import sqlite3


class MiniDB:
    def __init__(self, db_path=":memory:"):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.conn.commit()

    def insert(self, value):
        cur = self.conn.execute("INSERT INTO records (value) VALUES (?)", (value,))
        self.conn.commit()
        return cur.lastrowid

    def get(self, record_id):
        row = self.conn.execute(
            "SELECT id, value FROM records WHERE id = ?", (record_id,)
        ).fetchone()
        return dict(row) if row else None

    def list(self):
        rows = self.conn.execute("SELECT id, value FROM records ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def update(self, record_id, value):
        cur = self.conn.execute(
            "UPDATE records SET value = ? WHERE id = ?", (value, record_id)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def delete(self, record_id):
        cur = self.conn.execute("DELETE FROM records WHERE id = ?", (record_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def close(self):
        self.conn.close()


if __name__ == "__main__":
    db = MiniDB()
    print("created in-memory database")

    record_id = db.insert("hello world")
    print("insert:", record_id)

    print("get:", db.get(record_id))

    db.insert("second record")
    print("list:", db.list())

    db.update(record_id, "hello updated world")
    print("update:", db.get(record_id))

    db.delete(record_id)
    print("delete:", record_id, "->", db.get(record_id))

    print("list after delete:", db.list())
    db.close()
