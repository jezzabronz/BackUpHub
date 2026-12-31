"""Job and storage sensors."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfInformation
from homeassistant.util import dt as dt_util

from .entity import BackUpHubEntity, add_as_found, jobs


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data

    def build(status):
        found = {}
        for where in ("storage", "plain_storage"):
            if status.get(where):
                found[f"{where}_used"] = lambda w=where: Used(coordinator, w)
                found[f"{where}_free"] = lambda w=where: Free(coordinator, w)
        for key, (label, _) in jobs(status).items():
            found[f"{key}_status"] = lambda k=key, n=label: Status(coordinator, k, n)
            found[f"{key}_success"] = lambda k=key, n=label: LastSuccess(coordinator, k, n)
        return found

    add_as_found(entry, async_add_entities, build)


class Storage(BackUpHubEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT
    suffix = ""

    def __init__(self, coordinator, where):
        super().__init__(coordinator, f"{where}_{self.suffix}")
        self.where = where
        self._attr_translation_key = f"{where}_{self.suffix}"

    @property
    def disk(self):
        return self.coordinator.status.get(self.where)

    @property
    def exists(self):
        return bool(self.disk)


class Used(Storage):
    _attr_native_unit_of_measurement = PERCENTAGE
    suffix = "used"

    @property
    def native_value(self):
        return self.disk["used_percent"] if self.disk else None


class Free(Storage):
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.GIBIBYTES
    _attr_suggested_display_precision = 1
    suffix = "free"

    @property
    def native_value(self):
        return self.disk["free"] if self.disk else None


class Job(BackUpHubEntity, SensorEntity):
    suffix = ""

    def __init__(self, coordinator, key, label):
        super().__init__(coordinator, f"job_{key}_{self.suffix}")
        self.key = key
        self._attr_translation_placeholders = {"job": label}

    @property
    def job(self):
        return jobs(self.coordinator.status).get(self.key, (None, None))[1]

    @property
    def exists(self):
        return self.job is not None


class Status(Job):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["never", "running", "ok", "warning", "failed"]
    _attr_translation_key = "job_status"
    suffix = "status"

    @property
    def native_value(self):
        return self.job["status"] if self.job else None

    @property
    def extra_state_attributes(self):
        if not self.job:
            return None
        following = self.job["next"]
        return {"overdue": self.job["overdue"], "message": self.job["message"],
                "next_run": dt_util.utc_from_timestamp(following) if following else None}


class LastSuccess(Job):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "job_success"
    suffix = "success"

    @property
    def native_value(self):
        return dt_util.utc_from_timestamp(self.job["last_success"]) if self.job and self.job["last_success"] else None
