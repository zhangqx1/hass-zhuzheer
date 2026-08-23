"""Zhuzher access-control integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ZhuzherApi
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_DEVICE_ID,
    CONF_PROJECT_CODE,
    CONF_REFRESH_TOKEN,
    DOMAIN,
)
from .coordinator import ZhuzherCoordinator
from .models import ZhuzherTokens

PLATFORMS = [Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Zhuzher from a config entry."""

    async def async_save_tokens(tokens: ZhuzherTokens) -> None:
        data = {
            **entry.data,
            CONF_ACCESS_TOKEN: tokens.access_token,
        }
        if tokens.refresh_token:
            data[CONF_REFRESH_TOKEN] = tokens.refresh_token
        hass.config_entries.async_update_entry(entry, data=data)

    api = ZhuzherApi(
        async_get_clientsession(hass),
        entry.data[CONF_ACCESS_TOKEN],
        entry.data[CONF_DEVICE_ID],
        entry.data.get(CONF_PROJECT_CODE, ""),
        entry.data.get(CONF_REFRESH_TOKEN, ""),
        async_save_tokens,
    )
    coordinator = ZhuzherCoordinator(hass, api, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_remove_empty_legacy_door_devices(hass, entry)
    return True


def _async_remove_empty_legacy_door_devices(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Remove obsolete per-door devices after their entities have been moved."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    account = entry.unique_id or entry.entry_id
    current_identifier = (DOMAIN, f"community:{account}")

    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if current_identifier in device.identifiers:
            continue
        if er.async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        ):
            continue
        device_registry.async_remove_device(device.id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
