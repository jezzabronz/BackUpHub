"""BackUpHub: backup monitoring."""
from homeassistant.const import Platform

from .coordinator import BackUpHubCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass, entry):
    coordinator = BackUpHubCoordinator(hass, entry)
    # Carry on even if the machine is down right now: that is when its problem sensor matters.
    await coordinator.async_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
