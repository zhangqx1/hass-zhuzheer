"""Exceptions for the Zhuzher integration."""


class ZhuzherError(Exception):
    """Base exception."""


class ZhuzherAuthError(ZhuzherError):
    """Authentication failed or the token expired."""


class ZhuzherConnectionError(ZhuzherError):
    """The remote service could not be reached."""


class ZhuzherResponseError(ZhuzherError):
    """The remote service returned an unexpected response."""


class ZhuzherNoProjectError(ZhuzherError):
    """No project/community could be determined for the account."""


class ZhuzherCaptchaRequiredError(ZhuzherError):
    """The SMS endpoint requires an image captcha."""


class ZhuzherUnsupportedError(ZhuzherError):
    """The requested door cannot be opened from the cloud."""
