"""Shared entity code."""
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


def jobs(status):
    """Every job as {key: (label, job)}. On a server, jobs are grouped by client."""
    if status.get("role") == "server":
        return {f"{c['id']}_{j['id']}": (f"{c['name']} {j['name']}", j) for c in status["clients"] for j in c["jobs"]}
    return {str(j["id"]): (j["name"], j) for j in status.get("jobs", [])}


def add_as_found(entry, async_add_entities, build):
    """build(status) returns {unique key: function making the entity}. New jobs appear by themselves."""
    known = set()

    @callback
    def update():
        found = build(entry.runtime_data.status)
        new = [make() for key, make in found.items() if key not in known]
        known.update(found)
        if new:
            async_add_entities(new)

    update()
    entry.async_on_unload(entry.runtime_data.async_add_listener(update))


class BackUpHubEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, key):
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)}, name=entry.title, manufacturer="BackUpHub",
            sw_version=coordinator.status.get("version"))

    @property
    def available(self):
        return self.coordinator.reachable and self.exists

    @property
    def exists(self):
        return True
