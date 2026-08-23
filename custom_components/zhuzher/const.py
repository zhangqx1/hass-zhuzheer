"""Constants for the Zhuzher integration."""

from datetime import timedelta

DOMAIN = "zhuzher"

CONF_ACCESS_TOKEN = "access_token"
CONF_DEVICE_ID = "device_id"
CONF_MOBILE = "mobile"
CONF_PROJECT_CODE = "project_code"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_SMS_CODE = "sms_code"

# Current clients route legacy Chaos services through the authenticated API gateway.
BASE_URL = "https://api.5th.zone/p/chaos/"
AUTH_BASE_URL = "https://api.5th.zone/"
WANRUI_BASE_URL = "https://acs.vankeservice.com/acs-app-api/"

APP_VERSION = "6.0.37"
API_VERSION = "20260818"
PLATFORM = "Android"

LOGIN_AES_KEY = b"wgZ5ht7SUzXhuHa42QFEJ34JdzpCbGcR"
APP_CLIENT_KEY = "d0f42e4t0x3z3ung70flqcp1lf3h8nox"
APP_CLIENT_SECRET = "i3uu1u16d46m4e9txingtsncme8fm5gt"

# These are application-level identifiers shipped in the official Android client.
# They identify the Zhuzher client, not the user's account.
WANRUI_KEY = "9d3e8cba94ff8e5497789d4de83bb13f"
WANRUI_ACCESS_TOKEN = "d58cd6d071fb26ef8db45383bece64c6"
WANRUI_MCH_ID = "vk7ae91a4d5d514067a027452e444128e5"

UPDATE_INTERVAL = timedelta(minutes=30)

CHANNEL_YUNDING = "yunding"
CHANNEL_EASYGO = "easygo"
CHANNEL_WANRUI = "wanrui"

CHANNEL_NAMES = {
    CHANNEL_YUNDING: "云丁",
    CHANNEL_EASYGO: "睿易行",
    CHANNEL_WANRUI: "万睿",
}
