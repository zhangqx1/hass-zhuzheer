"""Data update coordinator for Zhuzher."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ZhuzherApi
from .const import DOMAIN, UPDATE_INTERVAL
from .exceptions import ZhuzherAuthError, ZhuzherError
from .models import ZhuzherDoor

_LOGGER = logging.getLogger(__name__)


class ZhuzherCoordinator(DataUpdateCoordinator[dict[str, ZhuzherDoor]]):
    """Keep the discovered door list current."""

    def __init__(
        self, hass: HomeAssistant, api: ZhuzherApi, entry: ConfigEntry
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=UPDATE_INTERVAL,
            config_entry=entry,
        )
        self.api = api
        self.entry = entry
        self._open_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[str, ZhuzherDoor]:
        try:
            return await self.api.async_get_doors(self.data)
        except ZhuzherAuthError as err:
            raise ConfigEntryAuthFailed from err
        except ZhuzherError as err:
            raise UpdateFailed(str(err)) from err

    async def async_open_door(self, door: ZhuzherDoor) -> None:
        """Serialize open commands to avoid accidental duplicate requests."""
        async with self._open_lock:
            try:
                await self.api.async_open_door(door)
            except ZhuzherAuthError as err:
                self.entry.async_start_reauth(self.hass)
                raise ConfigEntryAuthFailed from err
