"""Encrypted backups sent straight to rented storage: Backblaze B2, Amazon S3, and others that speak the same language."""
import json
import re
import urllib.parse

from pydantic import BaseModel, Field

from .encrypted import Restic, ResticError

AGAIN = 20 * 3600  # deleting old backups reads and writes a lot, which costs money, so not after every backup


class Place(BaseModel):
    url: str = Field(max_length=300, pattern=r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?/?$")
    bucket: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,62}$")
    folder: str = Field(default="backuphub", pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}$")
    region: str = Field(default="", pattern=r"^[A-Za-z0-9-]{0,50}$")
    key_id: str = Field(min_length=1, max_length=300)
    secret: str | None = Field(default=None, max_length=500)        # None keeps the saved one
    recovery_key: str | None = Field(default=None, max_length=200)  # of a machine that was lost, to open its backups


def host(place):
    """(name, port)"""
    u = urllib.parse.urlsplit(place["url"])
    return u.hostname, u.port or (443 if u.scheme == "https" else 80)


class Cloud(Restic):
    def __init__(self, place, cache_dir=None, proxy=None, rate=None):
        """proxy only works for https. rate is bytes a second, for the others."""
        super().__init__(f"s3:{place['url'].rstrip('/')}/{place['bucket']}/{place['folder']}", place["key"], cache_dir=cache_dir, connect_timeout=20,
                         proxy=proxy if place["url"].startswith("https:") else None)
        self.env = {k: v for k, v in self.env.items() if not k.startswith("AWS_")}
        self.env.update(AWS_ACCESS_KEY_ID=place["key_id"], AWS_SECRET_ACCESS_KEY=place["secret"])
        if place["region"]:
            self.env["AWS_DEFAULT_REGION"] = place["region"]
        if rate and not place["url"].startswith("https:"):
            self.base += ["--limit-upload", str(max(1, int(rate / 1024)))]

    def check_connection(self):
        """restic goes on trying with a wrong key, so look at what it says meanwhile."""
        try:
            super().check_connection()
        except ResticError as e:
            raise e if e.code in (10, 12) else ResticError(plain(str(e)), e.code) from None

    def prepare(self):
        """Opens what is there, or makes it. Returns whether it was there already."""
        try:
            self.check_connection()
            return True
        except ResticError as e:
            if e.code == 12:
                raise ResticError("There are backups in that folder already, made with another recovery key. Choose another folder, or enter that key") from None
            if e.code != 10:
                raise
        try:
            self.init()
        except ResticError as e:
            raise ResticError(plain(str(e))) from None
        return False

    def stored(self):
        """Bytes that are paid for"""
        return json.loads(self._run("stats", "--mode", "raw-data", timeout=600))["total_size"]


def plain(text):
    for sign, meaning in (("InvalidAccessKeyId|Key Id you provided does not exist|key ID .*not valid|Malformed Access Key", "The storage does not know this key ID"), ("SignatureDoesNotMatch|signature we calculated", "The secret key is not right"),
                          ("NoSuchBucket|specified bucket does not exist|bucket does not exist", "There is no bucket with that name. Make it at your provider first"), ("AccessDenied|Access Denied|not entitled", "This key may not use that bucket"),
                          ("no such host|connection refused|did not respond|i/o timeout", "Nothing answers at that address")):
        if re.search(sign, text, re.I):
            return meaning
    return "The storage refused: " + text[:300]
