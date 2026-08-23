"""Door-open buttons for Zhuzher."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CHANNEL_NAMES, DOMAIN
from .coordinator import ZhuzherCoordinator
from .exceptions import ZhuzherError
from .models import ZhuzherDoor

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a button for every discovered door."""
    coordinator: ZhuzherCoordinator = hass.data[DOMAIN][entry.entry_id]
    known: set[str] = set()

    @callback
    def async_add_new_entities() -> None:
        new_ids = set(coordinator.data) - known
        if not new_ids:
            return
        async_add_entities(
            ZhuzherDoorButton(coordinator, entry, coordinator.data[door_id])
            for door_id in sorted(new_ids)
        )
        known.update(new_ids)

    async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(async_add_new_entities))


class ZhuzherDoorButton(CoordinatorEntity[ZhuzherCoordinator], ButtonEntity):
    """A cloud-open action for one access-control device."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:door-open"

    def __init__(
        self,
        coordinator: ZhuzherCoordinator,
        entry: ConfigEntry,
        door: ZhuzherDoor,
    ) -> None:
        super().__init__(coordinator)
        self._door_id = door.door_id
        account = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{account}:{door.door_id}:open"
        self._attr_name = door.name
        self._community_identifier = f"community:{account}"
        self._community_name = entry.title
        self._attr_entity_registry_enabled_default = door.network_open

    @property
    def door(self) -> ZhuzherDoor | None:
        """Return the newest representation of this door."""
        return self.coordinator.data.get(self._door_id)

    @property
    def available(self) -> bool:
        """Cloud-only doors are available when discovery is current."""
        door = self.door
        return bool(super().available and door and door.network_open)

    @property
    def device_info(self) -> DeviceInfo:
        """Group every door action under one community device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._community_identifier)},
            name=self._community_name,
            manufacturer="万科物业 / 住这儿",
            model="小区门禁",
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose capabilities without leaking opaque vendor payloads."""
        door = self.door
        if door is None:
            return {}
        attributes: dict[str, Any] = {
            "channel": door.channel,
            "channel_name": CHANNEL_NAMES.get(door.channel, door.channel),
            "supports_remote_open": door.network_open,
            "supports_bluetooth_open": door.bluetooth_open,
        }
        if door.online is not None:
            attributes["reported_online"] = door.online
        if door.project_code:
            attributes["project_code"] = door.project_code
        if door.house_code:
            attributes["house_code"] = door.house_code
        return attributes

    async def async_press(self) -> None:
        """Send a remote-open request."""
        door = self.door
        if door is None:
            raise HomeAssistantError("该门禁已不在住这儿返回的门禁列表中")
        try:
            await self.coordinator.async_open_door(door)
        except ZhuzherError as err:
            raise HomeAssistantError(str(err)) from err
