"""Config flow for Panasonic SmartLaundry (DevTools-based code entry)."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.helpers import aiohttp_client

from .api import (
    PanasonicAuthError,
    PanasonicLaundryClient,
    build_authorize_url,
    extract_authorization_code,
    extract_state,
    generate_pkce,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_APPLIANCE_ID,
    CONF_COM_ID,
    CONF_NICKNAME,
    CONF_PRODUCT_CODE,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class _LoginError(Exception):
    """ログインの失敗. key は画面に出す文言(strings.json の error)."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class PanasonicWasherConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Panasonic SmartLaundry."""

    VERSION = 1

    def __init__(self) -> None:
        self._code_verifier: str | None = None
        self._state: str | None = None
        self._authorize_url: str | None = None
        self._reauth_entry: ConfigEntry | None = None

    def _show_login_form(
        self, step_id: str, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required("authorization_code"): str}),
            description_placeholders={"authorize_url": self._authorize_url or ""},
            errors=errors or {},
        )

    def _start_login(self) -> None:
        self._code_verifier, code_challenge = generate_pkce()
        self._state = secrets.token_urlsafe(16)
        self._authorize_url = build_authorize_url(code_challenge, self._state)

    async def _async_login(
        self, pasted: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """貼り付けられた code をトークンに替え、機器の一覧を取る. 失敗は _LoginError."""
        code = extract_authorization_code(pasted)
        if not code or not self._code_verifier:
            raise _LoginError("invalid_input")
        # URL ごと貼ったときは、この画面から始めたログインの結果かを確かめる
        state = extract_state(pasted)
        if state is not None and state != self._state:
            raise _LoginError("state_mismatch")

        session = aiohttp_client.async_get_clientsession(self.hass)
        try:
            raw = await PanasonicLaundryClient.exchange_code_for_tokens(
                session, code, self._code_verifier
            )
        except PanasonicAuthError as err:
            _LOGGER.warning("Code exchange failed: %s", err)
            raise _LoginError("auth_failed") from err
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            _LOGGER.warning("Code exchange failed: %s", type(err).__name__)
            raise _LoginError("cannot_connect") from err
        if not raw.get("access_token") or not raw.get("refresh_token"):
            _LOGGER.warning("Code exchange returned no tokens")
            raise _LoginError("auth_failed")

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=int(raw.get("expires_in", 86400))
        )
        client = PanasonicLaundryClient(
            session=session,
            access_token=raw["access_token"],
            refresh_token=raw["refresh_token"],
            token_expires_at=expires_at,
        )
        try:
            devices = await client.get_devices()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Failed to fetch devices: %s", err or type(err).__name__)
            raise _LoginError("devices_failed") from err
        return {
            CONF_ACCESS_TOKEN: client.access_token,
            CONF_REFRESH_TOKEN: client.refresh_token,
            CONF_TOKEN_EXPIRES_AT: client.token_expires_at.isoformat(),
        }, devices

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Show authorize URL → ask user for code."""
        if user_input is None:
            self._start_login()
            return self._show_login_form("user")

        try:
            tokens, devices = await self._async_login(user_input["authorization_code"])
        except _LoginError as err:
            return self._show_login_form("user", {"base": err.key})

        if not devices:
            return self.async_abort(reason="no_devices")

        # 初期実装: 最初の 1 機器のみ自動採用 (複数対応は将来課題)
        device = devices[0]

        # 既存の同じ appliance_id があれば中止
        await self.async_set_unique_id(device["appliance_id"])
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=device.get("nickname") or device.get("product_code", "Washer"),
            data={
                CONF_APPLIANCE_ID: device["appliance_id"],
                CONF_PRODUCT_CODE: device.get("product_code", ""),
                CONF_COM_ID: device.get("com_id", ""),
                CONF_NICKNAME: device.get("nickname", ""),
                **tokens,
            },
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Triggered by HA when ConfigEntryAuthFailed is raised.

        正常運用では発生しない。refresh_token chain が壊れた等の例外時のみ.
        """
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step shown to user during reauth — same DevTools-code flow as initial setup."""
        assert self._reauth_entry is not None
        if user_input is None:
            self._start_login()
            return self._show_login_form("reauth_confirm")

        try:
            tokens, devices = await self._async_login(user_input["authorization_code"])
        except _LoginError as err:
            return self._show_login_form("reauth_confirm", {"base": err.key})

        # 機器の所有者(CLUB Panasonic アカウント)が変わっていないか確認
        target_id = self._reauth_entry.data.get(CONF_APPLIANCE_ID)
        if not any(d.get("appliance_id") == target_id for d in devices):
            return self.async_abort(reason="appliance_mismatch")

        self.hass.config_entries.async_update_entry(
            self._reauth_entry, data={**self._reauth_entry.data, **tokens}
        )
        await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
        return self.async_abort(reason="reauth_successful")
