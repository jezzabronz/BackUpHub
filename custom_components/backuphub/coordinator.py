"""Reads status from one BackUpHub machine."""
from __future__ import annotations

import base64
from datetime import timedelta
import json
import logging

import aiohttp

from homeassistant.const import CONF_HOST
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_CODE, DOMAIN

_LOGGER = logging.getLogger(__name__)
# Polls that must fail in a row before it counts as a problem, so a restart does not raise an alert.
MAX_MISSES = 5


class InvalidCode(Exception):
    """The connection code is not usable."""


class Refused(Exception):
    """The machine did not accept the code."""


def parse_code(code):
    try:
        data = json.loads(base64.urlsafe_b64decode(code.strip()))
        return int(data["p"]), bytes.fromhex(data["f"]), str(data["t"])
    except (ValueError, KeyError, TypeError) as err:
        raise InvalidCode from err


async def fetch(hass, host, code):
    """The certificate is self-signed, so check it against the fingerprint in the code."""
    port, fingerprint, token = parse_code(code)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    async with async_get_clientsession(hass).get(
        f"https://{host}:{port}/api/monitor",
        headers={"Authorization": f"Bearer {token}"},
        ssl=aiohttp.Fingerprint(fingerprint),
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        if response.status == 401:
            raise Refused
        response.raise_for_status()
        return await response.json()


class BackUpHubCoordinator(DataUpdateCoordinator):
    """An unreachable machine is a result to report, not an error, so alerts still work."""

    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(seconds=60))
        self.misses = 0
        self.status = {}

    @property
    def reachable(self):
        return self.misses == 0 and bool(self.status)

    @property
    def problems(self):
        if self.misses >= MAX_MISSES:
            return [f"Home Assistant cannot reach BackUpHub at {self.config_entry.data[CONF_HOST]}"]
        return self.status.get("problems", [])

    async def _async_update_data(self):
        try:
            self.status = await fetch(self.hass, self.config_entry.data[CONF_HOST], self.config_entry.data[CONF_CODE])
            self.misses = 0
        except Refused as err:
            self.misses += 1
            raise ConfigEntryAuthFailed("The connection code no longer works") from err
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            self.misses += 1
            _LOGGER.debug("Could not read BackUpHub: %r", err)
        return self.status
