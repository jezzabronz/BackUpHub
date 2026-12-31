"""When a job is due. Times are this machine's local time."""
import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Schedule(BaseModel):
    freq: Literal["off", "hourly", "daily", "weekly"] = "off"
    every: Literal[1, 2, 3, 4, 6, 8, 12] = 6
    time: str = Field(default="02:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = []

    @model_validator(mode="after")
    def check(self):
        if any(d not in range(7) for d in self.days):
            raise ValueError("Days must be 0 (Monday) to 6 (Sunday)")
        if self.freq == "weekly" and not self.days:
            raise ValueError("Choose at least one day")
        return self


def around(s, now):
    """(latest due time not after now, next due time), or (None, None) when off."""
    if s.freq == "off":
        return None, None
    hour, minute = map(int, s.time.split(":"))
    times = []
    for offset in range(-8, 9):
        day = now.date() + dt.timedelta(days=offset)
        if s.freq == "hourly":
            times += [dt.datetime.combine(day, dt.time(h)) for h in range(0, 24, s.every)]
        elif s.freq == "daily" or day.weekday() in s.days:
            times.append(dt.datetime.combine(day, dt.time(hour, minute)))
    return max(t for t in times if t <= now), min(t for t in times if t > now)
