"""Set up BackUpHub from the Home Assistant UI."""
import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.const import CONF_HOST

from .const import CONF_CODE, DOMAIN
from .coordinator import InvalidCode, Refused, fetch


class BackUpHubConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _check(self, data):
        try:
            return await fetch(self.hass, data[CONF_HOST], data[CONF_CODE]), {}
        except InvalidCode:
            return None, {CONF_CODE: "invalid_code"}
        except Refused:
            return None, {CONF_CODE: "refused"}
        except aiohttp.ServerFingerprintMismatch:
            return None, {"base": "wrong_machine"}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return None, {"base": "cannot_connect"}

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            user_input = {CONF_HOST: user_input[CONF_HOST].strip(), CONF_CODE: user_input[CONF_CODE].strip()}
            status, errors = await self._check(user_input)
            if status:
                await self.async_set_unique_id(status["id"])
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_create_entry(title=f"BackUpHub {status['role']}", data=user_input)
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_CODE): str})
        return self.async_show_form(step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        errors = {}
        if user_input is not None:
            entry = self._get_reauth_entry()
            data = {**entry.data, CONF_CODE: user_input[CONF_CODE].strip()}
            status, errors = await self._check(data)
            if status:
                await self.async_set_unique_id(status["id"])
                self._abort_if_unique_id_mismatch(reason="wrong_machine")
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({vol.Required(CONF_CODE): str}), errors=errors)
