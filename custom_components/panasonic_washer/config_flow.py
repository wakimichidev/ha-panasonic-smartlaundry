"""Config flow for Panasonic SmartLaundry (DevTools-based code entry)."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.helpers import aiohttp_client

from .api import (
    PanasonicAuthError,
    PanasonicLaundryClient,
    build_authorize_url,
    extract_authorization_code,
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


class PanasonicWasherConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Panasonic SmartLaundry."""

    VERSION = 1

    def __init__(self) -> None:
        self._code_verifier: str | None = None
        self._state: str | None = None
        self._authorize_url: str | None = None
        self._reauth_entry: ConfigEntry | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Show authorize URL → ask user for code."""
        errors: dict[str, str] = {}

        if user_input is None:
            self._code_verifier, code_challenge = generate_pkce()
            self._state = secrets.token_urlsafe(16)
            self._authorize_url = build_authorize_url(code_challenge, self._state)

            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema(
                    {vol.Required("authorization_code"): str}
                ),
                description_placeholders={"authorize_url": self._authorize_url},
            )

        code = extract_authorization_code(user_input["authorization_code"])
        if not code or not self._code_verifier:
            errors["base"] = "invalid_input"
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        session = aiohttp_client.async_get_clientsession(self.hass)
        try:
            tokens = await PanasonicLaundryClient.exchange_code_for_tokens(
                session, code, self._code_verifier
            )
        except PanasonicAuthError as err:
            _LOGGER.warning("Code exchange failed: %s", err)
            errors["base"] = "auth_failed"
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        client = PanasonicLaundryClient(
            session=session,
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            token_expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=int(tokens.get("expires_in", 86400))),
        )

        try:
            devices = await client.get_devices()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Failed to fetch devices: %s", err)
            errors["base"] = "devices_failed"
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        if not devices:
            return self.async_abort(reason="no_devices")

        # 初期実装: 最初の 1 機器のみ自動採用 (複数対応は将来課題)
        device = devices[0]

        # 既存の同じ appliance_id があれば updates
        await self.async_set_unique_id(device["appliance_id"])
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=device.get("nickname") or device.get("product_code", "Washer"),
            data={
                CONF_APPLIANCE_ID: device["appliance_id"],
                CONF_PRODUCT_CODE: device.get("product_code", ""),
                CONF_COM_ID: device.get("com_id", ""),
                CONF_NICKNAME: device.get("nickname", ""),
                CONF_ACCESS_TOKEN: tokens["access_token"],
                CONF_REFRESH_TOKEN: tokens["refresh_token"],
                CONF_TOKEN_EXPIRES_AT: (
                    datetime.now(timezone.utc)
                    + timedelta(seconds=int(tokens.get("expires_in", 86400)))
                ).isoformat(),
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
        errors: dict[str, str] = {}

        if user_input is None:
            self._code_verifier, code_challenge = generate_pkce()
            self._state = secrets.token_urlsafe(16)
            self._authorize_url = build_authorize_url(code_challenge, self._state)

            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=vol.Schema(
                    {vol.Required("authorization_code"): str}
                ),
                description_placeholders={"authorize_url": self._authorize_url},
            )

        code = extract_authorization_code(user_input["authorization_code"])
        if not code or not self._code_verifier:
            errors["base"] = "invalid_input"
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        session = aiohttp_client.async_get_clientsession(self.hass)
        try:
            tokens = await PanasonicLaundryClient.exchange_code_for_tokens(
                session, code, self._code_verifier
            )
        except PanasonicAuthError as err:
            _LOGGER.warning("Reauth code exchange failed: %s", err)
            errors["base"] = "auth_failed"
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        # 機器の所有者(CLUB Panasonic アカウント)が変わっていないか確認
        client = PanasonicLaundryClient(
            session=session,
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            token_expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=int(tokens.get("expires_in", 86400))),
        )
        try:
            devices = await client.get_devices()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Reauth device fetch failed: %s", err)
            errors["base"] = "devices_failed"
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=vol.Schema({vol.Required("authorization_code"): str}),
                description_placeholders={
                    "authorize_url": self._authorize_url or ""
                },
                errors=errors,
            )

        target_id = self._reauth_entry.data.get(CONF_APPLIANCE_ID)
        if not any(d.get("appliance_id") == target_id for d in devices):
            return self.async_abort(reason="appliance_mismatch")

        new_data = {
            **self._reauth_entry.data,
            CONF_ACCESS_TOKEN: tokens["access_token"],
            CONF_REFRESH_TOKEN: tokens["refresh_token"],
            CONF_TOKEN_EXPIRES_AT: (
                datetime.now(timezone.utc)
                + timedelta(seconds=int(tokens.get("expires_in", 86400)))
            ).isoformat(),
        }
        self.hass.config_entries.async_update_entry(
            self._reauth_entry, data=new_data
        )
        await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
        return self.async_abort(reason="reauth_successful")
