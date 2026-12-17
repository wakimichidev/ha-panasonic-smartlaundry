"""Select platform for Panasonic SmartLaundry — 遠隔操作で送るコース(0.1.15)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
from . import remote


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PanasonicWasherCoordinator = hass.data[DOMAIN][entry.entry_id]
    # 遠隔で選べるコースがない機種(機種情報がない・コースを書き込めない)では作らない
    if remote.remote_course_options(coordinator.profile):
        async_add_entities([RemoteCourseSelect(coordinator, entry)])


class RemoteCourseSelect(CoordinatorEntity[PanasonicWasherCoordinator], SelectEntity):
    """遠隔スタート・予約で送るコース.

    選択肢はアプリで遠隔操作に選べるコース(機種の表から. NA-VX9800 は 28). HA で選んでいなければ、本体で選んである
    コースを表示する(それが選べないコースなら空). スタート・予約を送ると選択は本体のコースに戻る.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "remote_course"
    _attr_icon = "mdi:format-list-checks"

    def __init__(self, coordinator: PanasonicWasherCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        appliance_id = entry.data[CONF_APPLIANCE_ID]
        self._attr_unique_id = f"{appliance_id}_remote_course"
        # 表示名 → コースの値(名前が重なる機種では値を添えた名前になる)
        self._options_map = remote.remote_course_options(coordinator.profile)
        self._attr_options = list(self._options_map)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, appliance_id)},
            name=entry.data.get(CONF_NICKNAME) or "Panasonic Washer",
            manufacturer=MANUFACTURER,
            model=entry.data.get(CONF_PRODUCT_CODE),
            sw_version=entry.data.get(CONF_COM_ID),
        )

    @property
    def current_option(self) -> str | None:
        cid = self.coordinator.selected_remote_course()
        for name, value in self._options_map.items():
            if value == cid:
                return name
        return None

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "chosen_in_ha": self.coordinator.remote_course is not None,
        }

    async def async_select_option(self, option: str) -> None:
        cid = self._options_map.get(option)
        if cid is None:
            raise ValueError(f"unknown course: {option}")
        self.coordinator.remote_course = cid
        self.async_write_ha_state()
