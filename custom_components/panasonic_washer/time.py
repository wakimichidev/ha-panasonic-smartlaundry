"""Time platform for Panasonic SmartLaundry — 予約の終了時刻(0.1.15)."""
from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PanasonicWasherCoordinator = hass.data[DOMAIN][entry.entry_id]
    if entity_supported(coordinator.profile, "reservation_finish"):
        async_add_entities([ReservationFinishTime(coordinator, entry)])


class ReservationFinishTime(
    CoordinatorEntity[PanasonicWasherCoordinator], TimeEntity, RestoreEntity
):
    """予約ボタンで送る終了時刻(時:分). 今より前なら翌日のその時刻. 再起動後も値を残す."""

    _attr_has_entity_name = True
    _attr_translation_key = "reservation_finish"
    _attr_icon = "mdi:clock-end"

    def __init__(self, coordinator: PanasonicWasherCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        appliance_id = entry.data[CONF_APPLIANCE_ID]
        self._attr_unique_id = f"{appliance_id}_reservation_finish"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, appliance_id)},
            name=entry.data.get(CONF_NICKNAME) or "Panasonic Washer",
            manufacturer=MANUFACTURER,
            model=entry.data.get(CONF_PRODUCT_CODE),
            sw_version=entry.data.get(CONF_COM_ID),
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in (None, "unknown", "unavailable"):
            try:
                self.coordinator.reservation_finish = time.fromisoformat(last.state)
            except ValueError:
                pass

    @property
    def native_value(self) -> time | None:
        return self.coordinator.reservation_finish

    async def async_set_value(self, value: time) -> None:
        self.coordinator.reservation_finish = value.replace(second=0, microsecond=0)
        self.async_write_ha_state()
