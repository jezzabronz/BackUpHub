"""Which old backups are no longer needed. Only the server uses this: a client must never decide what is deleted."""
import datetime

from pydantic import BaseModel, Field


class Keep(BaseModel):
    enabled: bool = True
    recent: int = Field(default=2, ge=1, le=366)     # days in which every backup is kept
    daily: int = Field(default=14, ge=0, le=1000)    # then the last one of this many days, weeks and months
    weekly: int = Field(default=8, ge=0, le=1000)
    monthly: int = Field(default=6, ge=0, le=1000)
    months: int = Field(default=6, ge=1, le=240)     # nothing older than this, and deleted files go from the trash can

    @property
    def longest(self):
        return datetime.timedelta(days=round(self.months * 30.44))


def old_snapshots(listing, keep):
    """Ids of the encrypted backups to delete, from a listing. Each job's are counted by themselves."""
    jobs = {}
    for s in listing:
        jobs.setdefault((s["name"], tuple(s["paths"])), {})[s["id"]] = datetime.datetime.fromtimestamp(s["time"])
    return [i for times in jobs.values() for i in expired(times, keep)]


def expired(times, keep):
    """The ids to delete from {id: datetime}. Ages count back from the newest backup, so a machine that has been off for
    a long time keeps its whole history. The newest backup always stays."""
    if not times:
        return set()
    order = sorted(times, key=lambda i: times[i], reverse=True)
    newest = times[order[0]]
    kept = {i for i in order if newest - times[i] <= datetime.timedelta(days=keep.recent)}
    for count, period in ((keep.daily, lambda t: t.date()), (keep.weekly, lambda t: t.isocalendar()[:2]), (keep.monthly, lambda t: (t.year, t.month))):
        seen = set()
        for i in order:
            if period(times[i]) not in seen and len(seen) < count:
                seen.add(period(times[i]))
                kept.add(i)
    return {i for i in order[1:] if i not in kept or newest - times[i] > keep.longest}
