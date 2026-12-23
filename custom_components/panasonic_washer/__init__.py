"""Panasonic SmartLaundry integration setup."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.storage import Store

from .api import PanasonicLaundryClient
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_APPLIANCE_ID,
    CONF_COM_ID,
    CONF_PRODUCT_CODE,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    DOMAIN,
)
from .coordinator import PanasonicWasherCoordinator
from .profile import ModelProfile

PROFILE_STORE_VERSION = 1

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.TIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Panasonic SmartLaundry from a config entry."""
    session = aiohttp_client.async_get_clientsession(hass)

    expires_str = entry.data.get(CONF_TOKEN_EXPIRES_AT)
    expires_at = (
        datetime.fromisoformat(expires_str)
        if expires_str
        else datetime.now(timezone.utc)
    )

    client = PanasonicLaundryClient(
        session=session,
        access_token=entry.data[CONF_ACCESS_TOKEN],
        refresh_token=entry.data[CONF_REFRESH_TOKEN],
        token_expires_at=expires_at,
    )

    @callback
    def _save_tokens() -> None:
        """更新したトークンをすぐ設定に残す(次の要求が失敗しても失わないため)."""
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_ACCESS_TOKEN: client.access_token,
                CONF_REFRESH_TOKEN: client.refresh_token,
                CONF_TOKEN_EXPIRES_AT: client.token_expires_at.isoformat(),
            },
        )

    client.on_tokens_updated = _save_tokens

    profile = await _async_load_profile(hass, entry, client)
    _LOGGER.info(
        "model profile: %s / %s (source=%s, get=%d, set=%d, courses=%d)",
        profile.product_number,
        profile.com_id,
        profile.source,
        len(profile.get_keys),
        len(profile.set_keys),
        len(profile.courses),
    )

    coordinator = PanasonicWasherCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        appliance_id=entry.data[CONF_APPLIANCE_ID],
        profile=profile,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """統合を削除したとき、保存した機種の表も消す."""
    await _profile_store(hass, entry).async_remove()


def _profile_store(hass: HomeAssistant, entry: ConfigEntry) -> Store:
    return Store(hass, PROFILE_STORE_VERSION, f"{DOMAIN}.profile.{entry.entry_id}")


async def _async_load_profile(
    hass: HomeAssistant, entry: ConfigEntry, client: PanasonicLaundryClient
) -> ModelProfile:
    """機種の表を用意する(0.2.0). サーバー → 前回保存 → 同梱 → 共通の最小の表 の順.

    サーバーから取れたら helpers.storage に保存する(60 KB ほどあるので entry.data には置かない).
    どれが失敗しても統合の起動は止めない. 共通の最小の表のときは遠隔操作を送らない.
    """
    product_number = entry.data.get(CONF_PRODUCT_CODE) or ""
    com_id = entry.data.get(CONF_COM_ID) or ""
    store = _profile_store(hass, entry)

    if product_number and com_id:
        try:
            info = await client.get_device_info(product_number, com_id)
            dev = info["devices"][0]
            course_values = [
                p["value"]
                for c in dev["supported_cmds"][0]["cmds"]
                if c.get("id") == "00D0"
                for p in c.get("params") or []
            ]
            command = None
            if course_values:
                try:
                    command = await client.get_laundry_command(
                        product_number, com_id, course_values
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("laundry/command failed: %s %s", type(err).__name__, err)
                if not (command or {}).get("cmd_infos"):
                    # 欠けた表で、使える表を上書きしない
                    command = await _async_fallback_command(hass, store, com_id)
            profile = ModelProfile.from_server(dev, command, "server")
            await store.async_save(profile.raw)
            return profile
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("device/info failed, using stored/bundled profile: %s", err)

    try:
        stored = await store.async_load()
        if stored:
            return ModelProfile.from_stored(stored, "stored")
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("stored profile unreadable: %s", err)

    bundled = await hass.async_add_executor_job(ModelProfile.bundled, com_id)
    if bundled is not None:
        return bundled
    _LOGGER.warning(
        "no model profile for %s / %s; using generic tables, remote control disabled",
        product_number,
        com_id,
    )
    return ModelProfile.generic(product_number, com_id)


async def _async_fallback_command(
    hass: HomeAssistant, store: Store, com_id: str
) -> dict[str, Any] | None:
    """/laundry/command が取れないときのコースの情報. 前回保存 → 同梱 → なし(遠隔のコースなし)."""
    try:
        stored = await store.async_load()
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("stored profile unreadable: %s", err)
        stored = None
    if stored and (stored.get("laundry_command") or {}).get("cmd_infos"):
        return stored["laundry_command"]
    bundled = await hass.async_add_executor_job(ModelProfile.bundled, com_id)
    return bundled.raw.get("laundry_command") if bundled is not None else None
