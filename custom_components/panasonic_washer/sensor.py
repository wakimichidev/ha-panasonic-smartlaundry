"""Sensor platform for Panasonic SmartLaundry."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_APPLIANCE_ID,
    CONF_COM_ID,
    CONF_NICKNAME,
    CONF_PRODUCT_CODE,
    DOMAIN,
    MANUFACTURER,
    PHASE_NAMES_JA,
    PHASE_PAUSED,
)
from .coordinator import PanasonicWasherCoordinator
from .profile import entity_supported

_LOGGER = logging.getLogger(__name__)


def _compute_remaining_predicted(data: dict[str, Any]) -> int | None:
    """anchor (時刻, 残り分) と現在時刻からクライアント側でカウントダウンを補間.

    coordinator は 5 分間隔(or 30s HP モード)でしかサーバ値を更新しないので、
    その間の sensor 表示を 1 分粒度で更新するために計算する.
    """
    anchor_at_str = data.get("remaining_anchor_at")
    anchor_min = data.get("remaining_anchor_minutes")
    if anchor_at_str is None or anchor_min is None:
        return None
    if data.get("phase_raw") == PHASE_PAUSED:
        return anchor_min  # 一時停止中は減らない
    try:
        anchor_at = datetime.fromisoformat(anchor_at_str)
    except ValueError:
        return anchor_min
    elapsed_minutes = (datetime.now(timezone.utc) - anchor_at).total_seconds() / 60.0
    return max(0, int(round(anchor_min - elapsed_minutes)))


def _combine_brand_detail(brand: str | None, detail: str | None) -> str:
    """洗剤/柔軟剤の銘柄 + 投入種別を 1 行表示用に結合.

    例:
        ("ナノックス", "ジドウトウニュウ") → "ナノックス / ジドウトウニュウ"
        ("ソフラン", "プレミアム")        → "ソフラン / プレミアム"
        ("ナノックス", None)              → "ナノックス"
        (None, None)                       → "未設定"
    """
    b = (brand or "").strip()
    d = (detail or "").strip()
    if b and d:
        return f"{b} / {d}"
    if b:
        return b
    return "未設定"


SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="state",
        translation_key="state",
        icon="mdi:washing-machine",
    ),
    SensorEntityDescription(
        key="phase",
        translation_key="phase",
        icon="mdi:sync",
    ),
    SensorEntityDescription(
        key="course",
        translation_key="course",
        icon="mdi:format-list-bulleted",
    ),
    SensorEntityDescription(
        key="remaining_minutes",
        translation_key="remaining_minutes",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.DURATION,
    ),
    SensorEntityDescription(
        key="current_phase_minutes",
        translation_key="current_phase_minutes",
        icon="mdi:timer-sand",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.DURATION,
    ),
    SensorEntityDescription(
        key="remaining_predicted",
        translation_key="remaining_predicted",
        icon="mdi:timer-cog-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.DURATION,
    ),
    SensorEntityDescription(
        key="detergent",
        translation_key="detergent",
        icon="mdi:bottle-tonic",
    ),
    SensorEntityDescription(
        key="softener",
        translation_key="softener",
        icon="mdi:bottle-tonic-plus",
    ),
    # ─── 0.1.14 ─────────────────────────────────────────────
    SensorEntityDescription(
        key="transition",
        translation_key="transition",
        icon="mdi:state-machine",
    ),
    SensorEntityDescription(
        key="error_code",
        translation_key="error_code",
        icon="mdi:alert-circle-outline",
    ),
    SensorEntityDescription(
        key="firmware",
        translation_key="firmware",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="last_polled_at",
        translation_key="last_polled_at",
        icon="mdi:clock-check-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Panasonic SmartLaundry sensors."""
    coordinator: PanasonicWasherCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities = [
        PanasonicWasherSensor(coordinator, entry, desc)
        for desc in SENSOR_DESCRIPTIONS
        if entity_supported(coordinator.profile, desc.key)
    ]
    async_add_entities(entities)


class PanasonicWasherSensor(
    CoordinatorEntity[PanasonicWasherCoordinator], SensorEntity
):
    """Sensor entity backed by coordinator data."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PanasonicWasherCoordinator,
        entry: ConfigEntry,
        description: SensorEntityDescription,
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
    def native_value(self) -> Any:
        data = self.coordinator.data or {}
        key = self.entity_description.key

        if key == "state":
            return data.get("state")
        if key == "phase":
            phase_raw = data.get("phase_raw", "")
            return (
                PHASE_NAMES_JA.get(phase_raw)
                or self.coordinator.profile.known_value_name("0121", phase_raw)
                or f"unknown ({phase_raw})"
            )
        if key == "course":
            cid = data.get("course_id")
            if cid is None:
                return None
            return self.coordinator.profile.course_name(cid) or f"unknown ({cid:#04x})"
        if key == "remaining_minutes":
            return data.get("remaining_minutes")
        if key == "current_phase_minutes":
            return data.get("current_phase_minutes")
        if key == "remaining_predicted":
            return _compute_remaining_predicted(data)
        if key == "detergent":
            return _combine_brand_detail(
                data.get("detergent_brand"), data.get("detergent_detail")
            )
        if key == "softener":
            return _combine_brand_detail(
                data.get("softener_brand"), data.get("softener_detail")
            )
        if key == "last_polled_at":
            return data.get("last_polled_at")
        if key in ("transition", "error_code", "firmware"):
            return data.get(key)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data or {}
        key = self.entity_description.key
        if key == "phase":
            return {"phase_raw_hex": data.get("phase_raw")}
        if key == "course":
            return {
                "course_raw_hex": data.get("course_raw"),
                "wash_time_raw_hex": data.get("wash_time_raw"),
                **(data.get("course_settings") or {}),
            }
        if key == "detergent":
            return {
                "detail": data.get("detergent_detail"),
                "input_mode": data.get("detergent_mode"),
                "auto_amount": data.get("detergent_auto_amount"),
                "tank_low": data.get("detergent_low"),
            }
        if key == "softener":
            return {
                "detail": data.get("softener_detail"),
                "input_mode": data.get("softener_mode"),
                "auto_amount": data.get("softener_auto_amount"),
                "tank_low": data.get("softener_low"),
            }
        if key == "transition":
            return {"transition_raw_hex": data.get("transition_raw")}
        if key == "error_code":
            return {
                "error_raw_hex": data.get("error_raw"),
                "abnormal": data.get("abnormal"),
                "note": "U/H/F の読み方はアプリ由来(実機では異常の観測なし)",
            }
        if key == "current_phase_minutes":
            # 現フェーズ予定時間 (固定値)を attribute として併出
            return {
                "planned_total_minutes": data.get("current_phase_planned_minutes"),
            }
        if key == "remaining_predicted":
            return {
                "anchor_minutes": data.get("remaining_anchor_minutes"),
                "anchor_at": data.get("remaining_anchor_at"),
                "high_precision_active": data.get("high_precision_active"),
            }
        if key == "remaining_minutes":
            return {"source_epc": data.get("remaining_source_epc")}
        if key == "state":
            return {
                "is_running": data.get("is_running"),
                "is_fluffy_keep": data.get("is_fluffy_keep"),
                "filter_alarm": data.get("filter_alarm"),
                "raw_state": data.get("raw_state"),
                "transition_raw_hex": (data.get("raw_epcs") or {}).get("00E2"),
                "operation_mode": data.get("operation_mode"),
                "countdown_ban": data.get("countdown_ban"),
                "fluffy_keep_started_at": data.get("fluffy_keep_started_at"),
                "appliance_alive": data.get("appliance_alive"),
            }
        return None
