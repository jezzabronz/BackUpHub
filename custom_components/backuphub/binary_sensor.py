"""Problem and connection sensors."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import BackUpHubEntity, add_as_found


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def build(status):
        found = {"problem": lambda: Problem(coordinator)}
        if status.get("server"):
            found["server"] = lambda: ServerConnection(coordinator)
        for c in status.get("clients", []):
            found[c["id"]] = lambda c=c: ClientConnection(coordinator, c)
        return found

    add_as_found(entry, async_add_entities, build)


class Problem(BackUpHubEntity, BinarySensorEntity):
    """On when anything needs attention. Stays available when the machine is not."""
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "problem"

    def __init__(self, coordinator):
        super().__init__(coordinator, "problem")

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return bool(self.coordinator.problems)

    @property
    def extra_state_attributes(self):
        return {"problems": self.coordinator.problems, "summary": "\n".join(self.coordinator.problems)}


class ServerConnection(BackUpHubEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "server"

    def __init__(self, coordinator):
        super().__init__(coordinator, "server")

    @property
    def exists(self):
        return bool(self.coordinator.status.get("server"))

    @property
    def is_on(self):
        return self.exists and self.coordinator.status["server"]["connected"]


class ClientConnection(BackUpHubEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "client"

    def __init__(self, coordinator, client):
        super().__init__(coordinator, f"client_{client['id']}")
        self.client_id = client["id"]
        self._attr_translation_placeholders = {"client": client["name"]}

    @property
    def client(self):
        return next((c for c in self.coordinator.status.get("clients", []) if c["id"] == self.client_id), None)

    @property
    def exists(self):
        return self.client is not None

    @property
    def is_on(self):
        return self.exists and self.client["connected"]
