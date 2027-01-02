"""Codes from an authenticator app as a second step when signing in (RFC 6238)."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

import segno

STEP = 30


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code(secret, step):
    h = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = h[-1] & 15
    return f"{(struct.unpack('>I', h[at:at + 4])[0] & 0x7fffffff) % 1_000_000:06d}"


def matching(secret, given, after=0, now=None):
    """The time step this code is for, or None. Clocks may be half a minute off, and a code only works once."""
    given = "".join(given.split())
    here = int((now or time.time()) // STEP)
    found = None
    for step in (here - 1, here, here + 1):
        if hmac.compare_digest(code(secret, step).encode(), given.encode()) and step > after:
            found = step
    return found


def address(secret, machine):
    return f"otpauth://totp/{urllib.parse.quote('BackUpHub:' + machine)}?secret={secret}&issuer=BackUpHub"


def picture(text):
    """The rows of a QR code, as strings of 0 and 1"""
    return ["".join("1" if x else "0" for x in row) for row in segno.make(text, error="m").matrix]


def spare_codes():
    return [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(8)]
