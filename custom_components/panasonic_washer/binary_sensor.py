"""Binary sensor platform for Panasonic SmartLaundry."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_APPLIANCE_ID,
    CONF_COM_ID,
    CONF_NICKNAME,
    CONF_PRODUCT_CODE,
    DOMAIN,
    MANUFACTURER,
)
from .coordinator import PanasonicWasherCoordinator
from .profile import entity_supported


BINARY_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(
        key="running",
        translation_key="running",
        device_class=BinarySensorDeviceClass.RUNNING,
        icon="mdi:washing-machine",
    ),
    BinarySensorEntityDescription(
        key="remote_enabled",
        translation_key="remote_enabled",
        icon="mdi:remote",
    ),
    # ─── 0.1.14 ─────────────────────────────────────────────
    BinarySensorEntityDescription(
        key="filter_alarm",
        translation_key="filter_alarm",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:air-filter",
    ),
    BinarySensorEntityDescription(
        key="door_open",
        translation_key="door_open",
        device_class=BinarySensorDeviceClass.DOOR,
    ),
    BinarySensorEntityDescription(
        key="abnormal",
        translation_key="abnormal",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    BinarySensorEntityDescription(
        key="detergent_low",
        translation_key="detergent_low",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:bottle-tonic-outline",
    ),
    BinarySensorEntityDescription(
        key="softener_low",
        translation_key="softener_low",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:bottle-tonic-plus-outline",
    ),
    # LOCK の device_class は on=解錠なので使わない(on=ロック中)
    BinarySensorEntityDescription(
        key="child_lock",
        translation_key="child_lock",
        icon="mdi:lock",
    ),
    BinarySensorEntityDescription(
        key="reservation",
        translation_key="reservation",
        icon="mdi:timer-play-outline",
    ),
)

# coordinator.data のキーをそのまま is_on に使うもの
_DIRECT_KEYS = (
    "filter_alarm",
    "door_open",
    "abnormal",
    "detergent_low",
    "softener_low",
    "child_lock",
    "reservation",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PanasonicWasherCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities = [
        PanasonicWasherBinarySensor(coordinator, entry, desc)
        for desc in BINARY_DESCRIPTIONS
        if entity_supported(coordinator.profile, desc.key)
    ]
    async_add_entities(entities)


class PanasonicWasherBinarySensor(
    CoordinatorEntity[PanasonicWasherCoordinator], BinarySensorEntity
):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PanasonicWasherCoordinator,
        entry: ConfigEntry,
        description: BinarySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        appliance_id = entry.data[CONF_APPLIANCE_ID]
        self._attr_unique_id = f"{appliance_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, appliance_id)},
            name=entry.data.get(CONF_NICKNAME) or "Panasonic Washer",
            manufacturer=MANUFACTURER,
            model=entry.data.get(CONF_PRODUCT_CODE),
            sw_version=entry.data.get(CONF_COM_ID),
        )

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        key = self.entity_description.key
        if key == "running":
            return data.get("is_running")
        if key == "remote_enabled":
            return data.get("remote_enabled")
        if key in _DIRECT_KEYS:
            return data.get(key)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data or {}
        key = self.entity_description.key
        if key == "remote_enabled":
            return {"remote_raw_hex": data.get("remote_raw")}
        raw = data.get("raw_epcs") or {}
        if key == "filter_alarm":
            return {"phase_raw_hex": data.get("phase_raw")}
        if key == "door_open":
            # 電源 OFF の間は None(クラウドの値が閉のまま止まるため)
            return {"door_raw_hex": raw.get("00B0")}
        if key == "abnormal":
            return {
                "error_code": data.get("error_code"),
                "error_raw_hex": data.get("error_raw"),
            }
        if key == "detergent_low":
            return {"tank_raw_hex": raw.get("0136")}
        if key == "softener_low":
            return {"tank_raw_hex": raw.get("0137")}
        if key == "reservation":
            return {
                "relative_minutes": data.get("reservation_relative_minutes"),
                "start_relative_minutes": data.get(
                    "reservation_start_relative_minutes"
                ),
            }
        return None
