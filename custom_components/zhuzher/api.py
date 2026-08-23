"""Async client for the private APIs used by the Zhuzher Android app."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlencode, urljoin
from uuid import uuid4

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import (
    API_VERSION,
    APP_CLIENT_KEY,
    APP_CLIENT_SECRET,
    APP_VERSION,
    AUTH_BASE_URL,
    BASE_URL,
    CHANNEL_EASYGO,
    CHANNEL_WANRUI,
    CHANNEL_YUNDING,
    LOGIN_AES_KEY,
    PLATFORM,
    WANRUI_ACCESS_TOKEN,
    WANRUI_BASE_URL,
    WANRUI_KEY,
    WANRUI_MCH_ID,
)
from .exceptions import (
    ZhuzherAuthError,
    ZhuzherCaptchaRequiredError,
    ZhuzherConnectionError,
    ZhuzherNoProjectError,
    ZhuzherResponseError,
    ZhuzherUnsupportedError,
)
from .models import ZhuzherDoor, ZhuzherHouse, ZhuzherProfile, ZhuzherTokens

_LOGGER = logging.getLogger(__name__)


def _value(data: Mapping[str, Any], *names: str, default: Any = "") -> Any:
    """Return the first present, non-None key."""
    for name in names:
        if name in data and data[name] is not None:
            return data[name]
    return default


def _string(data: Mapping[str, Any], *names: str) -> str:
    value = _value(data, *names)
    return "" if value is None else str(value)


def _integer(data: Mapping[str, Any], *names: str, default: int = 0) -> int:
    try:
        return int(_value(data, *names, default=default))
    except (TypeError, ValueError):
        return default


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _compact_json(value: Mapping[str, Any]) -> str:
    """Serialize exactly as the Android client's Gson request body."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def make_wanrui_signature(body: Mapping[str, Any], timestamp: int) -> str:
    """Create the signature used by the Wanrui gateway."""
    encoded = base64.b64encode(_compact_json(body).encode()).decode()
    return hashlib.md5(  # noqa: S324 - required by the vendor protocol
        f"{encoded}{WANRUI_KEY}{timestamp}".encode()
    ).hexdigest()


def encrypt_mobile(mobile: str) -> str:
    """Encrypt a mobile number as expected by the Linksail login API."""
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(mobile.encode()) + padder.finalize()
    encryptor = Cipher(
        algorithms.AES(LOGIN_AES_KEY), modes.CBC(LOGIN_AES_KEY[:16])
    ).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(encrypted).decode()


class ZhuzherApi:
    """Client for Zhuzher's cloud door endpoints."""

    def __init__(
        self,
        session: ClientSession,
        access_token: str,
        device_id: str,
        project_code: str = "",
        refresh_token: str = "",
        token_update_callback: Callable[[ZhuzherTokens], Awaitable[None]] | None = None,
    ) -> None:
        self._session = session
        self._token = access_token.removeprefix("Bearer ").strip()
        self._device_id = device_id
        self._project_override = project_code.strip()
        self._refresh_token = refresh_token.strip()
        self._token_update_callback = token_update_callback
        self._refresh_lock = asyncio.Lock()
        self.profile: ZhuzherProfile | None = None
        self.houses: list[ZhuzherHouse] = []

    @property
    def project_code(self) -> str:
        """Return the configured or discovered project code."""
        if self._project_override:
            return self._project_override
        return self.profile.main_project_code if self.profile else ""

    def _headers(self, project_code: str = "") -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Version": APP_VERSION,
            "X-Platform": PLATFORM,
            "X-API-Version": API_VERSION,
            "X-Device-ID": self._device_id,
            "X-Timestamp": str(int(time.time() * 1000)),
            "User-Agent": f"Zhuzher-Android-{APP_VERSION}-HomeAssistant",
            "Accept": "application/json",
        }
        if project_code:
            headers["Zhuzher-Project-Code"] = project_code
        return headers

    async def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        project_code: str = "",
        json_body: Any = None,
        raw_json: str | None = None,
        success_codes: tuple[int, ...] = (200,),
        timeout_seconds: float = 20,
        absolute: bool = False,
        retry_auth: bool = True,
    ) -> Any:
        url = path_or_url if absolute else urljoin(BASE_URL, path_or_url)
        kwargs: dict[str, Any] = {
            "headers": self._headers(project_code),
            "timeout": ClientTimeout(total=timeout_seconds),
        }
        if raw_json is not None:
            kwargs["data"] = raw_json.encode()
            kwargs["headers"]["Content-Type"] = "application/json; charset=UTF-8"
        elif json_body is not None:
            kwargs["json"] = json_body

        try:
            response: ClientResponse
            async with self._session.request(method, url, **kwargs) as response:
                if response.status in (401, 403):
                    failed_token = self._token
                    if (
                        retry_auth
                        and not absolute
                        and await self.async_refresh_access_token(failed_token)
                    ):
                        return await self._request(
                            method,
                            path_or_url,
                            project_code=project_code,
                            json_body=json_body,
                            raw_json=raw_json,
                            success_codes=success_codes,
                            timeout_seconds=timeout_seconds,
                            absolute=absolute,
                            retry_auth=False,
                        )
                    raise ZhuzherAuthError("登录令牌已失效")
                try:
                    payload = await response.json(content_type=None)
                except (ValueError, json.JSONDecodeError) as err:
                    text = (await response.text())[:200]
                    raise ZhuzherResponseError(
                        f"接口返回了非 JSON 数据（HTTP {response.status}）：{text}"
                    ) from err
                if response.status >= 400:
                    raise ZhuzherResponseError(
                        "接口请求失败"
                        f"（HTTP {response.status}）：{self._message(payload)}"
                    )
        except ZhuzherAuthError:
            raise
        except (ClientError, TimeoutError) as err:
            raise ZhuzherConnectionError(f"无法连接住这儿服务：{err}") from err

        if not isinstance(payload, Mapping):
            raise ZhuzherResponseError("接口返回格式不正确")

        try:
            code = int(_value(payload, "code", "status", default=-1))
        except (TypeError, ValueError):
            code = -1
        if code in (401, 403):
            failed_token = self._token
            if (
                retry_auth
                and not absolute
                and await self.async_refresh_access_token(failed_token)
            ):
                return await self._request(
                    method,
                    path_or_url,
                    project_code=project_code,
                    json_body=json_body,
                    raw_json=raw_json,
                    success_codes=success_codes,
                    timeout_seconds=timeout_seconds,
                    absolute=absolute,
                    retry_auth=False,
                )
            raise ZhuzherAuthError(self._message(payload))
        if code not in success_codes:
            raise ZhuzherResponseError(
                f"接口返回错误代码 {code}：{self._message(payload)}"
            )
        # Chaos services are inconsistent across gateway generations: the
        # same response model may serialize its payload as either ``data`` or
        # ``result``.  Prefer an explicitly present ``data`` value (including
        # null), then fall back to ``result``.
        if "data" in payload:
            return payload["data"]
        return payload.get("result")

    def _auth_headers(self) -> dict[str, str]:
        """Return the unauthenticated headers used by the login service."""
        return {
            "X-Version": APP_VERSION,
            "X-Platform": PLATFORM,
            "X-API-Version": API_VERSION,
            "X-Device-ID": self._device_id,
            "X-Timestamp": str(int(time.time() * 1000)),
            "User-Agent": f"Zhuzher-Android-{APP_VERSION}-HomeAssistant",
            "Accept": "application/json",
        }

    async def _auth_request(self, path: str, body: Mapping[str, Any]) -> Any:
        """Call the Linksail identity service."""
        url = urljoin(AUTH_BASE_URL, path)
        try:
            async with self._session.post(
                url,
                json=body,
                headers=self._auth_headers(),
                timeout=ClientTimeout(total=20),
            ) as response:
                try:
                    payload = await response.json(content_type=None)
                except ValueError as err:
                    text = (await response.text())[:200]
                    raise ZhuzherResponseError(
                        f"登录接口返回了非 JSON 数据（HTTP {response.status}）：{text}"
                    ) from err
                if response.status >= 400:
                    raise ZhuzherResponseError(
                        "登录请求失败"
                        f"（HTTP {response.status}）：{self._message(payload)}"
                    )
        except (ClientError, TimeoutError) as err:
            raise ZhuzherConnectionError(f"无法连接住这儿登录服务：{err}") from err

        if not isinstance(payload, Mapping):
            raise ZhuzherResponseError("登录接口返回格式不正确")
        try:
            code = int(_value(payload, "code", default=-1))
        except (TypeError, ValueError):
            code = -1
        if code == 700:
            raise ZhuzherCaptchaRequiredError(
                "住这儿要求先完成图片验证码，请改用 App 访问令牌方式配置"
            )
        if code not in (0, 200):
            if code in (401, 403):
                raise ZhuzherAuthError(self._message(payload))
            raise ZhuzherResponseError(
                f"登录接口返回错误代码 {code}：{self._message(payload)}"
            )
        if "result" in payload:
            return payload["result"]
        return payload.get("data")

    async def async_send_sms(self, mobile: str) -> None:
        """Request a six-digit login code."""
        await self._auth_request(
            "linksail/api/captcha/sms/code",
            {"mobile": encrypt_mobile(mobile), "service": "login_user"},
        )

    async def async_login_sms(self, mobile: str, sms_code: str) -> ZhuzherTokens:
        """Exchange a mobile number and SMS code for tokens."""
        raw = _mapping(
            await self._auth_request(
                "linksail/api/mobile/login",
                {"mobile": encrypt_mobile(mobile), "captcha": sms_code.strip()},
            )
        )
        tokens = self._parse_tokens(raw)
        if not tokens.access_token:
            raise ZhuzherResponseError("登录成功响应中没有访问令牌")
        await self._set_tokens(tokens)
        return tokens

    async def async_refresh_access_token(self, failed_token: str = "") -> bool:
        """Refresh an expired access token once for concurrent callers."""
        if not self._refresh_token:
            return False
        async with self._refresh_lock:
            if failed_token and self._token != failed_token:
                return True
            try:
                raw = _mapping(
                    await self._auth_request(
                        "auth/v3/external/oauth/accessToken",
                        {
                            "clientKey": APP_CLIENT_KEY,
                            "clientSecret": APP_CLIENT_SECRET,
                            "grantType": "refresh_token",
                            "refreshToken": self._refresh_token,
                        },
                    )
                )
            except (ZhuzherAuthError, ZhuzherResponseError):
                return False
            tokens = self._parse_tokens(raw)
            if not tokens.access_token:
                return False
            await self._set_tokens(tokens)
            return True

    @staticmethod
    def _parse_tokens(raw: Mapping[str, Any]) -> ZhuzherTokens:
        return ZhuzherTokens(
            access_token=_string(raw, "accessToken", "access_token"),
            refresh_token=_string(raw, "refreshToken", "refresh_token"),
            expires=_integer(raw, "expires", "expiresIn"),
            user_id=_string(raw, "userID", "userId", "user_id"),
        )

    async def _set_tokens(self, tokens: ZhuzherTokens) -> None:
        self._token = tokens.access_token
        if tokens.refresh_token:
            self._refresh_token = tokens.refresh_token
        if self._token_update_callback is not None:
            await self._token_update_callback(tokens)

    @staticmethod
    def _message(payload: Any) -> str:
        if not isinstance(payload, Mapping):
            return str(payload)
        return str(_value(payload, "message", "msg", "error", default="未知错误"))

    async def async_get_profile(self) -> ZhuzherProfile:
        """Fetch the current user's profile and main property."""
        data = _mapping(await self._request("GET", "snare/api/zhuzher/user/detail"))
        profile = ZhuzherProfile(
            user_id=_string(data, "id", "userId", "user_id"),
            full_name=_string(data, "fullname", "fullName", "userName"),
            mobile=_string(data, "mobile", "phone"),
            main_project_code=_string(data, "mainProjectCode", "projectCode"),
            main_project_name=_string(data, "mainProjectName", "projectName"),
            main_house_code=_string(data, "mainHouseCode", "houseCode", "propertyCode"),
            main_house_name=_string(data, "mainHouseName", "houseName"),
            main_building_code=_string(
                data, "mainBuidingCode", "mainBuildingCode", "buildingCode"
            ),
            main_building_name=_string(
                data, "mainBuildingName", "mainBuidingName", "buildingName"
            ),
        )
        if not (self._project_override or profile.main_project_code):
            raise ZhuzherNoProjectError("账号没有主小区，请先在住这儿 App 中选择主小区")
        self.profile = profile
        return profile

    async def async_get_houses(
        self, profile: ZhuzherProfile, project_code: str
    ) -> list[ZhuzherHouse]:
        """Fetch account properties in one project."""
        try:
            raw = await self._request(
                "GET",
                f"snare/api/zhuzher/project/houses/{project_code}",
                project_code=project_code,
            )
            houses = [
                ZhuzherHouse(
                    project_code=_string(item, "projectCode") or project_code,
                    project_name=_string(item, "projectName"),
                    house_code=_string(item, "houseCode", "propertyCode"),
                    house_name=_string(item, "houseName"),
                    building_code=_string(item, "buildingCode"),
                )
                for item in _list(raw)
            ]
        except (ZhuzherConnectionError, ZhuzherResponseError) as err:
            _LOGGER.debug("Could not load house list, using main house: %s", err)
            houses = []

        if not houses and profile.main_house_code:
            houses = [
                ZhuzherHouse(
                    project_code=project_code,
                    project_name=profile.main_project_name,
                    house_code=profile.main_house_code,
                    house_name=profile.main_house_name,
                    building_code=profile.main_building_code,
                )
            ]
        self.houses = houses
        return houses

    async def async_get_doors(
        self, previous: Mapping[str, ZhuzherDoor] | None = None
    ) -> dict[str, ZhuzherDoor]:
        """Fetch and merge all three provider door lists.

        A transient failure or empty response from one provider retains that
        provider's last known list, matching the mobile app's cache behaviour.
        """
        profile = await self.async_get_profile()
        project_code = self.project_code
        houses = await self.async_get_houses(profile, project_code)
        previous = previous or {}

        calls = {
            CHANNEL_YUNDING: self._async_get_yunding(project_code),
            CHANNEL_EASYGO: self._async_get_easygo(project_code, houses),
            CHANNEL_WANRUI: self._async_get_wanrui(profile, project_code, houses),
        }
        results = await asyncio.gather(*calls.values(), return_exceptions=True)
        merged: dict[str, ZhuzherDoor] = {}
        failures: list[Exception] = []

        for channel, result in zip(calls, results, strict=True):
            old = {
                key: door for key, door in previous.items() if door.channel == channel
            }
            if isinstance(result, ZhuzherAuthError):
                raise result
            if isinstance(result, Exception):
                failures.append(result)
                merged.update(old)
                _LOGGER.warning("Unable to update %s doors: %s", channel, result)
                continue
            doors = {door.door_id: door for door in result}
            merged.update(doors or old)

        if len(failures) == len(calls) and not merged:
            raise ZhuzherConnectionError(
                "三个门禁通道均加载失败：" + "; ".join(str(err) for err in failures)
            )
        return merged

    async def _async_get_yunding(self, project_code: str) -> list[ZhuzherDoor]:
        raw = _mapping(
            await self._request(
                "GET",
                "fd/api/entrance/v1/devices?type=yunding",
                project_code=project_code,
            )
        )
        doors = [
            self._parse_yunding(item, project_code)
            for item in _list(raw.get("yunding"))
        ]
        return [door for door in doors if door.provider_id]

    async def _async_get_easygo(
        self, project_code: str, houses: Sequence[ZhuzherHouse]
    ) -> list[ZhuzherDoor]:
        body = [
            {
                "buildingCode": house.building_code,
                "houseCode": house.house_code,
                "projectCode": house.project_code or project_code,
            }
            for house in houses
            if house.house_code
        ]
        if not body:
            return []
        raw = await self._request(
            "POST",
            "spass/api/open/v2/devices",
            project_code=project_code,
            json_body=body,
        )
        doors = [self._parse_easygo(item, project_code) for item in _list(raw)]
        return [door for door in doors if door.provider_id]

    async def _async_get_wanrui(
        self,
        profile: ZhuzherProfile,
        project_code: str,
        houses: Sequence[ZhuzherHouse],
    ) -> list[ZhuzherDoor]:
        house = self._select_house(profile, project_code, houses)
        if not (profile.full_name and project_code and house.house_code):
            return []
        body = {
            "projectCode": project_code,
            "userName": profile.full_name,
            "propertyCode": house.house_code,
        }
        timestamp = int(time.time())
        query = urlencode(
            {"sign": make_wanrui_signature(body, timestamp), "timestamp": timestamp}
        )
        raw = await self._request(
            "POST",
            urljoin(WANRUI_BASE_URL, f"appi/busi/reserve/getAuthList?{query}"),
            project_code=project_code,
            raw_json=_compact_json(body),
            success_codes=(0,),
            timeout_seconds=5,
            absolute=True,
        )
        doors = [
            self._parse_wanrui(item, project_code, house.house_code)
            for item in _list(raw)
        ]
        return [door for door in doors if door.provider_id]

    @staticmethod
    def _select_house(
        profile: ZhuzherProfile,
        project_code: str,
        houses: Sequence[ZhuzherHouse],
    ) -> ZhuzherHouse:
        for house in houses:
            if house.house_code == profile.main_house_code:
                return house
        if houses:
            return houses[0]
        return ZhuzherHouse(
            project_code=project_code,
            project_name=profile.main_project_name,
            house_code=profile.main_house_code,
            house_name=profile.main_house_name,
            building_code=profile.main_building_code,
        )

    @staticmethod
    def _parse_yunding(item: Mapping[str, Any], project_code: str) -> ZhuzherDoor:
        provider_id = _string(item, "uuid", "sn")
        return ZhuzherDoor(
            door_id=f"{CHANNEL_YUNDING}:{provider_id}",
            provider_id=provider_id,
            name=_string(item, "description", "name", "sn") or "云丁门禁",
            channel=CHANNEL_YUNDING,
            project_code=project_code,
            network_open=True,
            bluetooth_open=False,
            online=None,
            raw=dict(item),
        )

    @staticmethod
    def _parse_easygo(item: Mapping[str, Any], project_code: str) -> ZhuzherDoor:
        provider_id = _string(item, "deviceId", "deviceCode", "sipNo")
        online_raw = _value(item, "onlineStatus", default=None)
        online = None if online_raw is None else _integer(item, "onlineStatus") == 1
        return ZhuzherDoor(
            door_id=f"{CHANNEL_EASYGO}:{provider_id}",
            provider_id=provider_id,
            name=_string(item, "deviceName", "name") or "睿易行门禁",
            channel=CHANNEL_EASYGO,
            project_code=_string(item, "projectCode") or project_code,
            house_code=_string(item, "houseCode"),
            network_open=_integer(item, "remoteOpen") == 1,
            bluetooth_open=_integer(item, "bluetooth") == 1,
            online=online,
            raw=dict(item),
        )

    @staticmethod
    def _parse_wanrui(
        item: Mapping[str, Any], project_code: str, house_code: str
    ) -> ZhuzherDoor:
        provider_id = _string(item, "devId", "deviceId")
        open_type = _integer(item, "openType")
        return ZhuzherDoor(
            door_id=f"{CHANNEL_WANRUI}:{provider_id}",
            provider_id=provider_id,
            name=_string(item, "devName", "deviceName") or "万睿门禁",
            channel=CHANNEL_WANRUI,
            project_code=project_code,
            house_code=house_code,
            network_open=open_type in (1, 3),
            bluetooth_open=open_type in (2, 3, 4),
            online=None,
            raw=dict(item),
        )

    async def async_open_door(self, door: ZhuzherDoor) -> None:
        """Open a door using its provider's cloud endpoint."""
        if not door.network_open:
            raise ZhuzherUnsupportedError(
                f"{door.name} 只支持手机蓝牙开门，Home Assistant 无法远程操作"
            )
        if door.channel == CHANNEL_YUNDING:
            query = urlencode({"uuid": door.provider_id})
            await self._request(
                "GET",
                f"fd/api/entrance/v1/open_access_control?{query}",
                project_code=door.project_code or self.project_code,
            )
            return
        if door.channel == CHANNEL_EASYGO:
            device_code = _string(door.raw, "deviceCode")
            if not device_code:
                raise ZhuzherResponseError(f"{door.name} 缺少 deviceCode")
            await self._request(
                "POST",
                "fd/api/entrance/v1/easygo/open",
                project_code=door.project_code or self.project_code,
                json_body={"device_code": device_code},
            )
            return
        if door.channel == CHANNEL_WANRUI:
            await self._async_open_wanrui(door)
            return
        raise ZhuzherUnsupportedError(f"不支持的门禁通道：{door.channel}")

    async def _async_open_wanrui(self, door: ZhuzherDoor) -> None:
        profile = self.profile
        if profile is None:
            profile = await self.async_get_profile()
        house = self._select_house(profile, door.project_code, self.houses)
        now_ms = int(time.time() * 1000)
        body = {
            "userName": profile.mobile,
            "devId": door.provider_id,
            "openUnique": uuid4().hex,
            "openDate": str(now_ms),
            "devName": door.provider_id,
            "openWay": "3",
            "buildingCode": house.building_code or profile.main_building_code,
            "propertyCode": door.house_code or house.house_code,
            "projectCode": door.project_code or self.project_code,
        }
        timestamp = int(time.time())
        query = urlencode(
            {
                "sign": make_wanrui_signature(body, timestamp),
                "timestamp": timestamp,
                "accessToken": WANRUI_ACCESS_TOKEN,
                "mchId": WANRUI_MCH_ID,
            }
        )
        await self._request(
            "POST",
            urljoin(WANRUI_BASE_URL, f"appi/busi/remote/openRemote?{query}"),
            project_code=door.project_code or self.project_code,
            raw_json=_compact_json(body),
            success_codes=(0,),
            timeout_seconds=10,
            absolute=True,
        )
