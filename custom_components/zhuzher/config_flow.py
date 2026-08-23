"""Config flow for the Zhuzher integration."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import ZhuzherApi
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_DEVICE_ID,
    CONF_MOBILE,
    CONF_PROJECT_CODE,
    CONF_REFRESH_TOKEN,
    CONF_SMS_CODE,
    DOMAIN,
)
from .exceptions import (
    ZhuzherAuthError,
    ZhuzherCaptchaRequiredError,
    ZhuzherConnectionError,
    ZhuzherNoProjectError,
    ZhuzherResponseError,
)
from .models import ZhuzherProfile

_MOBILE_PATTERN = re.compile(r"^1\d{10}$")
_MOBILE_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.TEL, autocomplete="tel")
)
_TOKEN_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
)


def _login_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Optional(
                CONF_MOBILE, default=defaults.get(CONF_MOBILE, "")
            ): _MOBILE_SELECTOR,
            vol.Optional(CONF_ACCESS_TOKEN, default=""): _TOKEN_SELECTOR,
            vol.Optional(
                CONF_PROJECT_CODE, default=defaults.get(CONF_PROJECT_CODE, "")
            ): str,
        }
    )


def _sms_schema() -> vol.Schema:
    return vol.Schema({vol.Required(CONF_SMS_CODE): str})


class ZhuzherConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a Zhuzher config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._mobile = ""
        self._project_code = ""
        self._device_id = ""
        self._reauth_entry: config_entries.ConfigEntry | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Accept either SMS login or a captured token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            mobile = user_input.get(CONF_MOBILE, "").strip()
            access_token = user_input.get(CONF_ACCESS_TOKEN, "").strip()
            self._project_code = user_input.get(CONF_PROJECT_CODE, "").strip()
            self._device_id = str(uuid4())

            if mobile:
                if not _MOBILE_PATTERN.fullmatch(mobile):
                    errors[CONF_MOBILE] = "invalid_mobile"
                else:
                    self._mobile = mobile
                    try:
                        await self._new_api("").async_send_sms(mobile)
                    except ZhuzherCaptchaRequiredError:
                        errors["base"] = "captcha_required"
                    except ZhuzherConnectionError:
                        errors["base"] = "cannot_connect"
                    except ZhuzherResponseError:
                        errors["base"] = "sms_failed"
                    else:
                        return await self.async_step_sms()
            elif access_token:
                try:
                    profile = await self._new_api(access_token).async_get_profile()
                except ZhuzherAuthError:
                    errors["base"] = "invalid_auth"
                except ZhuzherConnectionError:
                    errors["base"] = "cannot_connect"
                except ZhuzherNoProjectError:
                    errors["base"] = "no_project"
                except ZhuzherResponseError:
                    errors["base"] = "unknown"
                else:
                    return await self._async_create(profile, access_token, "")
            else:
                errors["base"] = "missing_credentials"

        return self.async_show_form(
            step_id="user", data_schema=_login_schema(user_input), errors=errors
        )

    async def async_step_sms(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Exchange the received SMS code for credentials."""
        if not self._mobile:
            return self.async_abort(reason="sms_session_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_SMS_CODE].strip()
            if not re.fullmatch(r"\d{6}", code):
                errors[CONF_SMS_CODE] = "invalid_sms_code"
            else:
                api = self._new_api("")
                try:
                    tokens = await api.async_login_sms(self._mobile, code)
                    profile = await api.async_get_profile()
                except ZhuzherAuthError:
                    errors["base"] = "invalid_sms_code"
                except ZhuzherConnectionError:
                    errors["base"] = "cannot_connect"
                except ZhuzherNoProjectError:
                    errors["base"] = "no_project"
                except ZhuzherResponseError:
                    errors["base"] = "invalid_sms_code"
                else:
                    return await self._async_create(
                        profile, tokens.access_token, tokens.refresh_token
                    )
        return self.async_show_form(
            step_id="sms", data_schema=_sms_schema(), errors=errors
        )

    async def _async_create(
        self,
        profile: ZhuzherProfile,
        access_token: str,
        refresh_token: str,
    ) -> FlowResult:
        selected_project = self._project_code or profile.main_project_code
        account_id = profile.user_id or profile.mobile
        await self.async_set_unique_id(f"{account_id}:{selected_project}")
        self._abort_if_unique_id_configured()
        title = profile.main_project_name or selected_project or "住这儿门禁"
        data = {
            CONF_ACCESS_TOKEN: access_token.removeprefix("Bearer ").strip(),
            CONF_PROJECT_CODE: self._project_code,
            CONF_DEVICE_ID: self._device_id,
        }
        if refresh_token:
            data[CONF_REFRESH_TOKEN] = refresh_token
        return self.async_create_entry(title=title, data=data)

    def _new_api(self, access_token: str, refresh_token: str = "") -> ZhuzherApi:
        return ZhuzherApi(
            async_get_clientsession(self.hass),
            access_token,
            self._device_id,
            self._project_code,
            refresh_token,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        """Start reauthentication without sending an SMS automatically."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        if self._reauth_entry is None:
            return self.async_abort(reason="reauth_failed")
        self._project_code = self._reauth_entry.data.get(CONF_PROJECT_CODE, "")
        self._device_id = self._reauth_entry.data[CONF_DEVICE_ID]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Accept a mobile number or replacement token for reauthentication."""
        errors: dict[str, str] = {}
        if user_input is not None:
            mobile = user_input.get(CONF_MOBILE, "").strip()
            token = user_input.get(CONF_ACCESS_TOKEN, "").strip()
            if mobile:
                if not _MOBILE_PATTERN.fullmatch(mobile):
                    errors[CONF_MOBILE] = "invalid_mobile"
                else:
                    self._mobile = mobile
                    try:
                        await self._new_api("").async_send_sms(mobile)
                    except ZhuzherCaptchaRequiredError:
                        errors["base"] = "captcha_required"
                    except ZhuzherConnectionError:
                        errors["base"] = "cannot_connect"
                    except ZhuzherResponseError:
                        errors["base"] = "sms_failed"
                    else:
                        return await self.async_step_reauth_sms()
            elif token:
                try:
                    await self._new_api(token).async_get_profile()
                except ZhuzherAuthError:
                    errors["base"] = "invalid_auth"
                except ZhuzherConnectionError:
                    errors["base"] = "cannot_connect"
                except (ZhuzherNoProjectError, ZhuzherResponseError):
                    errors["base"] = "unknown"
                else:
                    return self._finish_reauth(token, "")
            else:
                errors["base"] = "missing_credentials"

        schema = vol.Schema(
            {
                vol.Optional(CONF_MOBILE, default=""): _MOBILE_SELECTOR,
                vol.Optional(CONF_ACCESS_TOKEN, default=""): _TOKEN_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors
        )

    async def async_step_reauth_sms(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Finish reauthentication with an SMS code."""
        if not self._mobile:
            return self.async_abort(reason="sms_session_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_SMS_CODE].strip()
            if not re.fullmatch(r"\d{6}", code):
                errors[CONF_SMS_CODE] = "invalid_sms_code"
            else:
                api = self._new_api("")
                try:
                    tokens = await api.async_login_sms(self._mobile, code)
                    await api.async_get_profile()
                except ZhuzherAuthError:
                    errors["base"] = "invalid_sms_code"
                except ZhuzherConnectionError:
                    errors["base"] = "cannot_connect"
                except (ZhuzherNoProjectError, ZhuzherResponseError):
                    errors["base"] = "invalid_sms_code"
                else:
                    return self._finish_reauth(
                        tokens.access_token, tokens.refresh_token
                    )
        return self.async_show_form(
            step_id="reauth_sms", data_schema=_sms_schema(), errors=errors
        )

    def _finish_reauth(self, access_token: str, refresh_token: str) -> FlowResult:
        entry = self._reauth_entry
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        updates = {CONF_ACCESS_TOKEN: access_token.removeprefix("Bearer ").strip()}
        if refresh_token:
            updates[CONF_REFRESH_TOKEN] = refresh_token
        return self.async_update_reload_and_abort(entry, data_updates=updates)
