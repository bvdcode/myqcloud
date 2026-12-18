"""Asynchronous myQ account, device and authentication client."""

from importlib.metadata import version

from .auth import MyQLoginSession
from .client import MyQClient
from .const import MFA_METHOD_EMAIL, MFA_METHOD_SMS
from .exceptions import MyQApiError, MyQAuthenticationError, MyQError, MyQRateLimitError
from .keypad_power import KeypadPower
from .models import (
    GarageDoor,
    KeypadDevice,
    MyQAccount,
    MyQCamera,
    MyQDevices,
    MyQLight,
    OAuthTokens,
)
from .oauth import MyQAuth
from .opener_settings import OpenerSetting
from .worklight import WorkLightCommand

__version__ = version("myqcloud")

__all__ = [
    "MFA_METHOD_EMAIL",
    "MFA_METHOD_SMS",
    "GarageDoor",
    "KeypadDevice",
    "KeypadPower",
    "MyQAccount",
    "MyQApiError",
    "MyQAuth",
    "MyQAuthenticationError",
    "MyQCamera",
    "MyQClient",
    "MyQDevices",
    "MyQError",
    "MyQLight",
    "MyQLoginSession",
    "MyQRateLimitError",
    "OAuthTokens",
    "OpenerSetting",
    "WorkLightCommand",
    "__version__",
]
