"""Slows down sending, between the hours that were chosen."""
import datetime
import threading
import time

from pydantic import BaseModel, Field

CLOCK = r"^([01]\d|2[0-3]):[0-5]\d$"


class Limit(BaseModel):
    enabled: bool = False
    mbit: float = Field(default=10, ge=1, le=10000)
    always: bool = True
    start: str = Field(default="08:00", pattern=CLOCK)
    end: str = Field(default="23:00", pattern=CLOCK)

    def rate(self, now=None):
        """Bytes a second that may be sent now, or None without a limit"""
        if not self.enabled:
            return None
        t = (now or datetime.datetime.now()).strftime("%H:%M")
        inside = self.start <= t < self.end if self.start < self.end else t >= self.start or t < self.end
        return self.mbit * 125_000 if self.always or inside else None


class Bucket:
    """Shared by every connection, so that several at once do not add up to more."""

    def __init__(self, rate):
        self.rate, self.lock, self.next = rate, threading.Lock(), 0.0

    def take(self, n):
        """Waits until n more bytes may be sent."""
        rate = self.rate()
        if not rate:
            return
        with self.lock:
            now = time.monotonic()
            self.next = max(self.next, now - 0.25) + n / rate
            wait = self.next - now
        if wait > 0:
            time.sleep(wait)
