# myqcloud

[![PyPI](https://img.shields.io/pypi/v/myqcloud.svg)](https://pypi.org/project/myqcloud/)
[![Python](https://img.shields.io/pypi/pyversions/myqcloud.svg)](https://pypi.org/project/myqcloud/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Support on Ko-fi](https://img.shields.io/badge/Support_on_Ko--fi-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/bvdcode)

An async Python client for myQ garage doors, gates, lights and cameras.
It handles sign-in, token refresh, device discovery, commands, snapshots and push registration.

## Installation

Requires Python 3.12 or newer. From a checkout of this repository, run `python -m pip install .`.

## Discover devices

Reuse one client and one `aiohttp.ClientSession` per login. The caller owns the session
and supplies a synchronous callback to save tokens when they change.

```python
from collections.abc import Awaitable, Callable

from aiohttp import ClientSession
from myqcloud import (
    MFA_METHOD_EMAIL,
    MyQAuth,
    MyQClient,
    MyQLoginSession,
    OAuthTokens,
)


async def sign_in(
    session: ClientSession,
    email: str,
    password: str,
    get_code: Callable[[], Awaitable[str]],
    save_tokens: Callable[[OAuthTokens], None],
) -> MyQClient:
    login = MyQLoginSession(session)
    tokens = await login.async_start(email, password, MFA_METHOD_EMAIL)
    if tokens is None:
        tokens = await login.async_submit_mfa(await get_code())
    save_tokens(tokens)
    return MyQClient(session, MyQAuth(session, tokens, save_tokens))
```

Call `devices = await client.async_get_devices()` to get the doors, cameras and lights.
To resume a saved session, construct `MyQAuth` with the stored tokens and the same
callback. Keep the tokens in secure storage.

Each call to `async_get_devices()` fetches fresh device state once per account. Account
membership is cached for 15 minutes. Reuse the client across refreshes to keep that cache
and the per-service cooldowns in effect.

## Development

```sh
python -m pip install -e '.[test]'
ruff check .
ruff format --check .
mypy
python -m pytest
python -m build
```
