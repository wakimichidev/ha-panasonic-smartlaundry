"""サービス: 他の機種の機種情報を取ってファイルに書く(0.2.1、第 2 段の調査用).

panasonic_washer.fetch_model_profiles
  product_numbers: 取る品番の一覧(model_catalog.json にあるもの)
  all_models: true なら一覧の全機種(機種 ID ごとに最初の品番を 1 つ)
結果は /config/panasonic_washer_profiles/<com_id>.json と summary.json. 取るのは
GET /device/info と POST /laundry/command だけ(読み取り). 統合のトークンを使い、機種ごとに 2 秒あける.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
import homeassistant.helpers.config_validation as cv

from .const import DOMAIN
from .profile import BUNDLED_DIR

_LOGGER = logging.getLogger(__name__)

SERVICE_FETCH = "fetch_model_profiles"
OUT_DIRNAME = "panasonic_washer_profiles"
INTERVAL_SEC = 2.0

SCHEMA = vol.Schema(
    {
        vol.Optional("product_numbers", default=[]): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("all_models", default=False): cv.boolean,
    }
)


def load_catalog() -> list[dict[str, Any]]:
    return json.loads((BUNDLED_DIR / "model_catalog.json").read_text(encoding="utf-8"))["models"]


def pick_targets(
    catalog: list[dict[str, Any]], product_numbers: list[str], all_models: bool
) -> tuple[list[dict[str, Any]], list[str]]:
    """取る品番を決める. 一覧にない品番は返さず、unknown に入れる."""
    by_pn = {m["product_number"]: m for m in catalog}
    targets: list[dict[str, Any]] = []
    unknown: list[str] = []
    if all_models:
        seen: set[str] = set()
        for m in catalog:
            if m["com_id"] not in seen:
                seen.add(m["com_id"])
                targets.append(m)
    for pn in product_numbers:
        m = by_pn.get(pn)
        if m is None:
            unknown.append(pn)
        elif m not in targets:
            targets.append(m)
    return targets, unknown


def async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_FETCH):
        return

    async def _fetch(call: ServiceCall) -> None:
        coordinators = list(hass.data.get(DOMAIN, {}).values())
        if not coordinators:
            _LOGGER.warning("fetch_model_profiles: no configured washer")
            return
        client = coordinators[0].client
        catalog = await hass.async_add_executor_job(load_catalog)
        targets, unknown = pick_targets(
            catalog, call.data["product_numbers"], call.data["all_models"]
        )
        out_dir = Path(hass.config.path(OUT_DIRNAME))
        await hass.async_add_executor_job(lambda: out_dir.mkdir(exist_ok=True))
        summary: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "unknown_product_numbers": unknown,
            "results": [],
        }
        _LOGGER.info("fetch_model_profiles: %d models", len(targets))
        for i, m in enumerate(targets):
            if i:
                await asyncio.sleep(INTERVAL_SEC)
            pn, cid = m["product_number"], m["com_id"]
            result: dict[str, Any] = {"product_number": pn, "com_id": cid}
            try:
                info = await client.get_device_info(pn, cid)
                dev = (info.get("devices") or [None])[0]
                if not dev:
                    raise ValueError(f"no devices in response: {str(info)[:200]}")
                values = [
                    p["value"]
                    for c in (dev.get("supported_cmds") or [{}])[0].get("cmds") or []
                    if c.get("id") == "00D0"
                    for p in c.get("params") or []
                ]
                command = None
                if values:
                    await asyncio.sleep(INTERVAL_SEC)
                    try:
                        command = await client.get_laundry_command(pn, cid, values)
                    except Exception as err:  # noqa: BLE001
                        result["laundry_command_error"] = str(err)[:300]
                data = {
                    "_source": f"GET /device/info・POST /laundry/command({pn})、"
                    f"{datetime.now(timezone.utc).date().isoformat()} に統合のサービスで取得",
                    "device_info": dev,
                    "laundry_command": command,
                }
                path = out_dir / f"{cid}.json"
                text = json.dumps(data, ensure_ascii=False, indent=1)
                await hass.async_add_executor_job(path.write_text, text, "utf-8")
                result.update(
                    ok=True,
                    get=len((dev.get("supported_cmds") or [{}])[0].get("get") or []),
                    set=len((dev.get("supported_cmds") or [{}])[0].get("set") or []),
                    courses=len(values),
                )
            except Exception as err:  # noqa: BLE001
                result.update(ok=False, error=str(err)[:300])
            _LOGGER.info("fetch_model_profiles: %s", result)
            summary["results"].append(result)
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        text = json.dumps(summary, ensure_ascii=False, indent=1)
        await hass.async_add_executor_job(
            (out_dir / "summary.json").write_text, text, "utf-8"
        )

    hass.services.async_register(DOMAIN, SERVICE_FETCH, _fetch, schema=SCHEMA)
