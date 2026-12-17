"""Button platform for Panasonic SmartLaundry — force refresh and remote operation."""
from __future__ import annotations

from homeassistant.components.button import (
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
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


BUTTON_DESCRIPTIONS: tuple[ButtonEntityDescription, ...] = (
    ButtonEntityDescription(
        key="force_refresh",
        translation_key="force_refresh",
        icon="mdi:refresh",
    ),
    # 遠隔操作(0.1.15). 洗濯機で「遠隔操作」ボタンを押したときだけ受け付ける.
    # remote_start は一時停止中なら再開(00B2 = 41 だけ)を送る.
    ButtonEntityDescription(
        key="remote_start", translation_key="remote_start", icon="mdi:play"
    ),
    ButtonEntityDescription(
        key="remote_pause", translation_key="remote_pause", icon="mdi:pause"
    ),
    ButtonEntityDescription(
        key="remote_stop", translation_key="remote_stop", icon="mdi:stop"
    ),
    ButtonEntityDescription(
        key="remote_reserve",
        translation_key="remote_reserve",
        icon="mdi:timer-play-outline",
    ),
    ButtonEntityDescription(
        key="remote_cancel_reservation",
        translation_key="remote_cancel_reservation",
        icon="mdi:timer-off-outline",
    ),
)

_REMOTE_ACTIONS: dict[str, str] = {
    "remote_start": "start",
    "remote_pause": "pause",
    "remote_stop": "stop",
    "remote_reserve": "reserve",
    "remote_cancel_reservation": "cancel_reservation",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PanasonicWasherCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities = [
        PanasonicWasherButton(coordinator, entry, desc)
        for desc in BUTTON_DESCRIPTIONS
        if entity_supported(coordinator.profile, desc.key)
    ]
    # Remove buttons an earlier version created but this model does not get
    # (e.g. pause/stop on NA-VX9800, 0.3.1), so they do not linger as orphans.
    registry = er.async_get(hass)
    appliance_id = entry.data[CONF_APPLIANCE_ID]
    for desc in BUTTON_DESCRIPTIONS:
        if entity_supported(coordinator.profile, desc.key):
            continue
        entity_id = registry.async_get_entity_id(
            "button", DOMAIN, f"{appliance_id}_{desc.key}"
        )
        if entity_id:
            registry.async_remove(entity_id)
    async_add_entities(entities)


class PanasonicWasherButton(
    CoordinatorEntity[PanasonicWasherCoordinator], ButtonEntity
):
    """Button to manually trigger a force-fresh fetch from the appliance.

    本家アプリの「更新」ボタンと同等の挙動:`POST /device/control` で本体から
    50 EPC 一括取得 → サーバ cache も新鮮化 → HA の状態が即時更新される.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PanasonicWasherCoordinator,
        entry: ConfigEntry,
        description: ButtonEntityDescription,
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
    def available(self) -> bool:
        """遠隔操作のボタンは、本体で遠隔操作が許可(0x0100 = 01)のときだけ押せる(0.1.16).

        許可がなければ「利用不可」(灰色)にする. 値は HA が最後に読んだもので、押したときは
        改めて本体の値を取り直して確かめる(coordinator.async_remote).
        """
        if not super().available:
            return False
        if self.entity_description.key not in _REMOTE_ACTIONS:
            return True
        return bool((self.coordinator.data or {}).get("remote_enabled"))

    async def async_press(self) -> None:
        """force_refresh は強制取得、それ以外は遠隔操作を 1 回送る."""
        action = _REMOTE_ACTIONS.get(self.entity_description.key)
        if action is None:
            await self.coordinator.async_request_force_refresh()
            return
        await self.coordinator.async_remote(action)
