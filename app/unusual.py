"""Notices a backup in which far more files changed than usual. That can be ransomware, or a folder deleted by mistake.
Until someone has looked, no old backups of that job are deleted."""
import os
import time

SCHEMA = """CREATE TABLE IF NOT EXISTS changed(client TEXT, src TEXT, snapshot TEXT, at REAL, changed INTEGER, files INTEGER, usual INTEGER,
  state TEXT, PRIMARY KEY(client, src, snapshot));"""
FEW = int(os.environ.get("HUB_UNUSUAL_FILES", "500"))  # fewer changed files than this are never worth an alert
LOOK_BACK = 10


def judge(changed, files, before):
    """What is usual, if this many changed or deleted files is unusual, or else None. files is how many there were, and
    before is the numbers of the backups before this one."""
    usual = max(before, default=0)
    if changed < FEW:
        return None
    if len(before) >= 3 and changed > 5 * usual:
        return usual
    return usual if changed > files / 2 and changed > 2 * usual else None


class Watch:
    def __init__(self, db):
        self.db = db

    def look(self, cid, src, snapshots, count):
        """snapshots are oldest first. count(older, newer) gives (changed or deleted files, files in the older one)."""
        known = {r["snapshot"]: r for r in self.db.q("SELECT * FROM changed WHERE client=? AND src=?", cid, src)}
        # Those that are gone keep their numbers for a while, because they still show what is usual.
        for r in sorted((r for s, r in known.items() if s not in snapshots and r["state"] != "new"), key=lambda r: -r["at"])[LOOK_BACK:]:
            self.db.q("DELETE FROM changed WHERE client=? AND src=? AND snapshot=?", cid, src, r["snapshot"])
        first = not known
        for older, newer in list(zip(snapshots, snapshots[1:]))[-LOOK_BACK:]:
            if newer not in known:
                # When this starts on backups that are there already, only the newest is news.
                self.record(cid, src, newer, *count(older, newer), quiet=first and newer != snapshots[-1])

    def record(self, cid, src, snapshot, changed, files, quiet=False):
        before = [r["changed"] for r in self.db.q("SELECT changed FROM changed WHERE client=? AND src=? AND state!='new' ORDER BY at DESC LIMIT ?", cid, src, LOOK_BACK)]
        usual = judge(changed, files, before)
        state = "ok" if usual is None else "seen" if quiet else "new"
        self.db.q("INSERT OR REPLACE INTO changed VALUES(?,?,?,?,?,?,?,?)", cid, src, snapshot, time.time(), changed, files, usual, state)

    def waiting(self, cid, src=None):
        """What nobody has looked at yet, newest first."""
        rows = self.db.q("SELECT * FROM changed WHERE client=? AND state='new' ORDER BY at DESC", cid)
        return [r for r in rows if src is None or r["src"] == src]

    def fine(self, cid, src):
        self.db.q("UPDATE changed SET state='seen' WHERE client=? AND src=? AND state='new'", cid, src)

    def renamed(self, cid, src, names):
        for old, new in names.items():
            self.db.q("UPDATE OR REPLACE changed SET snapshot=? WHERE client=? AND src=? AND snapshot=?", new, cid, src, old)


def sentence(name, r):
    return f"{r['changed']:,} files changed or disappeared in {name}. " + (f"The most before that was {r['usual']:,}" if r["usual"] else "That is most of its files")
