"""Data models for the Zhuzher integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ZhuzherTokens:
    """OAuth-style credentials returned by the login service."""

    access_token: str
    refresh_token: str = ""
    expires: int = 0
    user_id: str = ""


@dataclass(frozen=True, slots=True)
class ZhuzherProfile:
    """The subset of a Zhuzher profile needed by the door APIs."""

    user_id: str
    full_name: str
    mobile: str
    main_project_code: str
    main_project_name: str
    main_house_code: str
    main_house_name: str
    main_building_code: str
    main_building_name: str


@dataclass(frozen=True, slots=True)
class ZhuzherHouse:
    """A property associated with the account."""

    project_code: str
    project_name: str
    house_code: str
    house_name: str
    building_code: str


@dataclass(frozen=True, slots=True)
class ZhuzherDoor:
    """A door returned by one of the three access providers."""

    door_id: str
    provider_id: str
    name: str
    channel: str
    project_code: str = ""
    house_code: str = ""
    network_open: bool = True
    bluetooth_open: bool = False
    online: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
