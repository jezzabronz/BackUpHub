"""Tells someone about problems by email or ntfy, for those without Home Assistant, and sends a summary every week."""
import datetime
import json
import os
import re
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

AGAIN = 86400  # a problem that stays is mentioned again after this long
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class Ntfy(BaseModel):
    enabled: bool = False
    url: str = Field(default="", max_length=500, pattern=r"^(https?://[^\s/?#]+/[^\s/?#]+/?)?$")
    token: str | None = Field(default=None, max_length=500)  # None leaves the saved one as it is


class Email(BaseModel):
    enabled: bool = False
    host: str = Field(default="", max_length=253, pattern=r"^[A-Za-z0-9.:-]*$")
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "tls", "none"] = "starttls"
    user: str = Field(default="", max_length=300)
    password: str | None = Field(default=None, max_length=500)
    sender: str = Field(default="", max_length=300, pattern=r"^[^\r\n]*$")
    to: str = Field(default="", max_length=1000, pattern=r"^[^\r\n]*$")


class Settings(BaseModel):
    ntfy: Ntfy = Ntfy()
    email: Email = Email()
    problems: bool = True
    weekly: bool = False
    day: int = Field(default=6, ge=0, le=6)
    hour: int = Field(default=18, ge=0, le=23)


def key(problem):
    """The same problem often has other numbers in it a minute later."""
    return re.sub(r"\d[\d.,:]*", "#", problem)


def due(s, last, now):
    """Whether the weekly summary should go now. One that was missed goes as soon as it can."""
    week = now - datetime.timedelta(days=(now.weekday() - s.day) % 7)
    at = week.replace(hour=s.hour, minute=0, second=0, microsecond=0)
    if at > now:
        at -= datetime.timedelta(days=7)
    return last < at.timestamp()


def send_ntfy(s, title, text, urgent=False):
    headers = {"Title": title.encode("ascii", "replace").decode(), "Tags": "warning" if urgent else "floppy_disk", "Priority": "high" if urgent else "default"}
    if s.get("token"):
        headers["Authorization"] = "Bearer " + s["token"]
    r = httpx.post(s["url"], content=text.encode(), headers=headers, timeout=20)
    if r.status_code >= 300:
        raise OSError(f"ntfy answered {r.status_code}: {r.text[:150]}")


def send_email(s, title, text, urgent=False):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = title, s["sender"] or s["user"], s["to"]
    m.set_content(text + "\n")
    trusted = ssl.create_default_context()
    with (smtplib.SMTP_SSL(s["host"], s["port"], timeout=20, context=trusted) if s["security"] == "tls" else smtplib.SMTP(s["host"], s["port"], timeout=20)) as c:
        if s["security"] == "starttls":
            c.starttls(context=trusted)
        if s["user"]:
            c.login(s["user"], s.get("password") or "")
        c.send_message(m)


WAYS = {"ntfy": send_ntfy, "email": send_email}


class Alerts:
    def __init__(self, db, title, problems, summary):
        """title() names this machine. problems() and summary() give lines of text."""
        self.db, self.title, self.problems, self.summary = db, title, problems, summary
        self.closing, self.seen, self.errors = threading.Event(), {}, {}

    def saved(self):
        return self.db.get("alerts") or Settings().model_dump()

    def send(self, title, text, urgent=False, only=None):
        """Returns {way: error} for those that did not work."""
        out, s = {}, self.saved()
        for way, go in WAYS.items():
            if s[way]["enabled"] and only in (None, way):
                try:
                    go(s[way], f"BackUpHub, {self.title()}: {title}", text, urgent)
                    self.errors.pop(way, None)
                except Exception as e:
                    out[way] = self.errors[way] = (str(e) or type(e).__name__)[:300]
        return out

    def check(self, now=None):
        now, s = now or time.time(), Settings(**self.saved())
        if not (s.ntfy.enabled or s.email.enabled):
            self.seen = {}
            return
        if s.problems:
            told, here = self.db.get("alerts-told") or {}, {key(p): p for p in self.problems()}
            # Only what is still there at the next look, so that a moment's trouble wakes nobody.
            fresh = [p for k, p in here.items() if k in self.seen and now - told.get(k, {"at": 0})["at"] >= AGAIN]
            gone = [t["text"] for k, t in told.items() if k not in here and k not in self.seen]
            self.seen = here
            works = True
            if fresh:
                works = len(self.send("needs a look", "\n".join(fresh), True)) < s.ntfy.enabled + s.email.enabled
                if works:
                    told.update({key(p): {"at": now, "text": p} for p in fresh})
            if gone:
                self.send("fixed", "No longer a problem:\n" + "\n".join(gone))
                told = {k: t for k, t in told.items() if k in here or t["text"] not in gone}
            if fresh or gone:
                self.db.set("alerts-told", told)
        if s.weekly and due(s, self.db.get("alerts-week") or 0, datetime.datetime.fromtimestamp(now)):
            self.db.set("alerts-week", now)
            self.send("your week in backups", "\n".join(self.summary()))

    def watch(self):
        wait = float(os.environ.get("HUB_ALERT_EVERY", "60"))
        while not self.closing.wait(wait):
            try:
                self.check()
            except Exception as e:
                print(f"Could not send alerts: {e!r}", flush=True)

    def start(self):
        threading.Thread(target=self.watch, daemon=True).start()

    def router(self, require):
        r = APIRouter(prefix="/api", dependencies=[Depends(require)])

        @r.get("/alerts")
        def show():
            s = json.loads(json.dumps(self.saved()))
            for way, secret in (("ntfy", "token"), ("email", "password")):
                s[way]["has_" + secret] = bool(s[way].pop(secret, None))
            return {**s, "errors": self.errors}

        @r.put("/alerts")
        def save(body: Settings):
            new, old = body.model_dump(), self.saved()
            for way, secret, place in (("ntfy", "token", "url"), ("email", "password", "host")):
                if new[way][secret] is None:
                    # A saved secret never goes to another address than the one it was typed in for.
                    new[way][secret] = old[way].get(secret) if new[way][place] == old[way][place] else None
            if body.ntfy.enabled and not body.ntfy.url:
                raise HTTPException(422, "Enter the address of the ntfy topic, such as https://ntfy.sh/a-long-secret-name")
            if body.email.enabled and not (body.email.host and body.email.to and (body.email.sender or body.email.user)):
                raise HTTPException(422, "Email needs a mail server, a sender and someone to send to")
            if body.weekly and not old["weekly"]:
                self.db.set("alerts-week", time.time())  # the first one comes on the day that was chosen
            self.db.set("alerts", new)
            self.errors.clear()
            return {"ok": True}

        @r.post("/alerts/test")
        def test():
            s = self.saved()
            if not (s["ntfy"]["enabled"] or s["email"]["enabled"]):
                raise HTTPException(409, "Turn on email or ntfy, and save, first")
            if wrong := self.send("test", "This is a test. Alerts from BackUpHub will look like this.\n\n" + "\n".join(self.summary())):
                raise HTTPException(502, ". ".join(f"{w}: {e}" for w, e in wrong.items()))
            return {"ok": True}
        return r
