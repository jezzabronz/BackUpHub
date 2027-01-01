"""Backups that are kept for ever, whatever the settings for old backups say. The server remembers them, so that it can
skip them, and so that a hacked client cannot let go of one."""
import time

SCHEMA = "CREATE TABLE IF NOT EXISTS pins(client TEXT, src TEXT, snapshot TEXT, note TEXT, at REAL, PRIMARY KEY(client, src, snapshot));"
MOST = 200  # for each client


class Pins:
    """src is a job as the web pages name it, or "" for encrypted backups, whose jobs the server cannot tell apart."""

    def __init__(self, db):
        self.db = db

    def of(self, cid, src):
        """{snapshot: note}"""
        return {r["snapshot"]: r["note"] for r in self.db.q("SELECT snapshot, note FROM pins WHERE client=? AND src=?", cid, src)}

    def add(self, cid, src, snapshot, note):
        """Returns False if this client has too many already."""
        full = self.db.q("SELECT count(*) AS n FROM pins WHERE client=? AND NOT (src=? AND snapshot=?)", cid, src, snapshot)[0]["n"] >= MOST
        if not full:
            self.db.q("INSERT OR REPLACE INTO pins VALUES(?,?,?,?,?)", cid, src, snapshot, note, time.time())
        return not full

    def remove(self, cid, src, snapshot):
        self.db.q("DELETE FROM pins WHERE client=? AND src=? AND snapshot=?", cid, src, snapshot)

    def renamed(self, cid, src, names):
        """Cleaning up old backups gives them new ids."""
        for old, new in names.items():
            self.db.q("UPDATE OR REPLACE pins SET snapshot=? WHERE client=? AND src=? AND snapshot=?", new, cid, src, old)
