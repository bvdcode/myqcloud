from __future__ import annotations

import time
import urllib.parse
from typing import cast

import pytest
from aiohttp import ClientSession

from myqcloud.auth import MyQLoginSession
from myqcloud.const import (
    BROWSER_USER_AGENT,
    IDENTITY_BASE_URL,
    MFA_METHOD_EMAIL,
    MFA_METHOD_SMS,
)
from myqcloud.exceptions import (
    MyQApiError,
    MyQAuthorizationDeniedError,
    MyQCloudflareChallengeError,
    MyQInvalidMfaError,
    MyQUnsupportedAuthPageError,
)

from .http import FakeResponse, FakeSession

LOGIN_HTML = """
<form method="post" action="/Account/Login?returnUrl=auth">
  <input type="hidden" name="__RequestVerificationToken" value="csrf-login">
  <input type="email" name="Email">
  <input type="password" name="Password">
</form>
"""


def _mfa_html(method: str, *, error: str | None = None) -> str:
    validation = (
        f'<div class="validation-summary-errors"><ul><li>{error}</li></ul></div>' if error else ""
    )
    return f"""
    {validation}
    <form method="post" action="/AccountMfa/VerifyOtp?returnUrl=auth">
      <input type="hidden" name="__RequestVerificationToken" value="csrf-mfa">
      <input type="hidden" name="SelectedMfaMethod" value="{method}">
      <input type="number" id="login_otp_input" name="Otp">
    </form>
    """


async def test_login_selects_email_and_exchanges_code() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", 302, headers={"Location": "/Account/Login?returnUrl=auth"}),
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse(
                "",
                302,
                headers={"Location": "/AccountMfa/VerifyOtp?returnUrl=auth"},
            ),
            FakeResponse("", body=_mfa_html("Sms")),
            FakeResponse("", body=_mfa_html("Email")),
            FakeResponse(
                "",
                302,
                headers={"Location": "/connect/authorize/callback?code=fresh-code"},
            ),
            FakeResponse(
                "",
                302,
                headers={"Location": "com.myqops://android?code=fresh-code"},
            ),
        ],
        post_responses=[
            FakeResponse("", body='{"token":"app-check","ttl":"3600s"}'),
            FakeResponse(
                "",
                body=('{"access_token":"access","refresh_token":"refresh","expires_in":3600}'),
            ),
        ],
    )
    login = MyQLoginSession(cast(ClientSession, session))

    assert await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL) is None
    authorize_call = session.calls[0]
    assert authorize_call.kwargs["headers"] == {
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-CH-UA": '"Chromium";v="153", "Google Chrome";v="153", "Not_A Brand";v="99"',
        "Sec-CH-UA-Mobile": "?1",
        "Sec-CH-UA-Platform": '"Android"',
        "User-Agent": BROWSER_USER_AGENT,
        "Upgrade-Insecure-Requests": "1",
    }
    switch_call = session.calls[4]
    assert switch_call.method == "GET"
    assert "selectedMfaMethod=Email" in switch_call.url

    tokens = await login.async_submit_mfa("123456")

    assert tokens.access_token == "access"
    assert tokens.refresh_token == "refresh"
    assert tokens.expires_at > time.time() + 3500
    token_call = session.calls[-1]
    assert token_call.kwargs["headers"]["Firebase-AppCheck-Token"] == "app-check"
    assert token_call.kwargs["data"]["code_verifier"]


@pytest.mark.parametrize("consent_required", [False, True])
async def test_sign_in_complete_resumes_authorization_after_mfa(consent_required: bool) -> None:
    callback = "/connect/authorize/callback?client_id=myq&redirect_uri=com.myqops%3A%2F%2Fandroid"
    query = urllib.parse.urlencode({"returnUrl": callback})
    complete = f"/Account/SignInComplete?{query}"
    consent = []
    if consent_required:
        consent = [
            FakeResponse("", 302, headers={"Location": f"/Consent?{query}"}),
            FakeResponse("", body=f'<form action="/Consent?{query}"></form>'),
            FakeResponse("", body="Consent recorded"),
        ]
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse("", body=_mfa_html("Email")),
            FakeResponse("", 302, headers={"Location": complete}),
            FakeResponse("", body=f'<script>window.location.replace("{callback}");</script>'),
            *consent,
            FakeResponse("", 302, headers={"Location": "com.myqops://android?code=verified"}),
        ],
        post_responses=[
            FakeResponse("", body='{"token":"app-check","ttl":"3600s"}'),
            FakeResponse(
                "", body='{"access_token":"access","refresh_token":"refresh","expires_in":3600}'
            ),
        ],
    )
    login = MyQLoginSession(cast(ClientSession, session))
    assert await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL) is None

    tokens = await login.async_submit_mfa("123456")

    assert tokens.access_token == "access"
    assert session.calls[4].method == "GET"
    assert session.calls[4].url == IDENTITY_BASE_URL + callback
    assert session.calls[-1].kwargs["data"]["code"] == "verified"


@pytest.mark.parametrize(
    "target",
    [
        "/Account/SignInComplete",
        "/Account/SignInComplete?returnUrl=https://example.org/connect/authorize/callback",
        "/Account/SignInComplete?returnUrl=//example.org/connect/authorize/callback",
        "/Account/SignInComplete?returnUrl=/other",
        "/Account/SignInComplete?returnUrl=https://[",
        "/Account/SignInComplete?returnUrl=/connect/authorize/callback%23fragment",
        "/Account/SignInComplete?returnUrl=/connect/authorize/callback&returnUrl=/other",
        "/Account/Login?returnUrl=/connect/authorize/callback",
        "https://example.org/Account/SignInComplete?returnUrl=/connect/authorize/callback",
    ],
)
async def test_untrusted_completion_does_not_resume_login(target: str) -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse("", 302, headers={"Location": target}),
            FakeResponse(
                "", body='<script>window.location.replace("https://example.org")</script>'
            ),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(MyQUnsupportedAuthPageError) as error:
        await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)

    assert "returnUrl" not in str(error.value)
    assert len(session.calls) == 3


async def test_sign_in_complete_rejects_interactive_challenge() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse(
                "",
                302,
                headers={
                    "Location": "/Account/SignInComplete?returnUrl=/connect/authorize/callback"
                },
            ),
            FakeResponse("", body="<title>Just a moment</title>"),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(MyQCloudflareChallengeError):
        await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)

    assert len(session.calls) == 3


async def test_invalid_mfa_can_be_retried() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", 302, headers={"Location": "/Account/Login?returnUrl=auth"}),
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse(
                "",
                302,
                headers={"Location": "/AccountMfa/VerifyOtp?returnUrl=auth"},
            ),
            FakeResponse("", body=_mfa_html("Email")),
            FakeResponse("", body=_mfa_html("Email", error="Incorrect one-time password.")),
            FakeResponse(
                "",
                302,
                headers={"Location": "/connect/authorize/callback?code=retry-code"},
            ),
            FakeResponse(
                "",
                302,
                headers={"Location": "com.myqops://android?code=retry-code"},
            ),
        ],
        post_responses=[
            FakeResponse("", body='{"token":"app-check"}'),
            FakeResponse(
                "",
                body=('{"access_token":"access","refresh_token":"refresh","expires_in":3600}'),
            ),
        ],
    )
    login = MyQLoginSession(cast(ClientSession, session))
    await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)

    with pytest.raises(MyQInvalidMfaError, match="Incorrect one-time password"):
        await login.async_submit_mfa("000000")

    tokens = await login.async_submit_mfa("123456")
    assert tokens.refresh_token == "refresh"


async def test_browser_login_preserves_pkce_for_code_exchange() -> None:
    session = FakeSession(
        post_responses=[
            FakeResponse("", body='{"token":"app-check"}'),
            FakeResponse(
                "",
                body=('{"access_token":"access","refresh_token":"refresh","expires_in":3600}'),
            ),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    authorization_url = login.start_browser()
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(authorization_url).query)["state"][0]
    tokens = await login.async_complete_browser(
        "com.myqops://android?code=browser-code"
        f"&state={state}&iss=https%3A%2F%2Fpartner-identity.myq-cloud.com"
    )

    assert tokens.refresh_token == "refresh"
    token_call = session.calls[-1]
    assert token_call.kwargs["data"]["code"] == "browser-code"
    assert token_call.kwargs["data"]["code_verifier"]


async def test_missing_login_form_reports_safe_page_summary() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse(
                "",
                302,
                headers={"Location": "/blocked?state=secret"},
            ),
            FakeResponse(
                "",
                403,
                "<html><title>private-title</title>"
                "<body>private-body driver@example.com</body></html>",
            ),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(MyQApiError, match=r"HTTP 403 at /blocked") as error:
        await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)

    assert str(error.value) == "The MyQ sign-in form was not found (HTTP 403 at /blocked)"


async def test_authorize_forbidden_starts_browser_fallback() -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse(
                "",
                403,
                '{ "isOk": false, "reason": "Resource not authorized", "id": 20 }',
            ),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(
        MyQAuthorizationDeniedError,
        match=r"HTTP 403 at /connect/authorize, reason=Resource not authorized",
    ):
        await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)


@pytest.mark.parametrize("method", [MFA_METHOD_EMAIL, MFA_METHOD_SMS])
@pytest.mark.parametrize(
    ("form_attributes", "control", "otp_name"),
    [
        ('action="/AccountMfa/VerifyOtp"', '<input name="Otp">', "Otp"),
        ("", '<input name="Pin" type="tel">', "Pin"),
        ('action=""', '<input name="Otp" data-disabled="false">', "Otp"),
        ('action="/verify"', '<input name="Pin" autocomplete="one-time-code">', "Pin"),
        ('action="/verify"', '<input title="Enter > 0" name="SecurityCode">', "SecurityCode"),
    ],
)
async def test_mfa_form_variants_complete_login(
    method: str, form_attributes: str, control: str, otp_name: str
) -> None:
    mfa_html = (
        f'<form method="post" {form_attributes}>'
        '<input name="csrf" type="hidden" value="csrf-value">'
        f'<input name="SelectedMfaMethod" type="hidden" value="{method}">'
        f'{control}<input name="OtpToken" type="hidden" value="otp-token"></form>'
    )
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse("", 302, headers={"Location": "/AccountMfa/VerifyOtp?flow=test"}),
            FakeResponse("", body=mfa_html),
            FakeResponse("", 302, headers={"Location": "com.myqops://android?code=auth-code"}),
        ],
        post_responses=[
            FakeResponse("", body='{"token":"app-check"}'),
            FakeResponse(
                "", body='{"access_token":"access","refresh_token":"refresh","expires_in":3600}'
            ),
        ],
    )
    login = MyQLoginSession(cast(ClientSession, session))

    assert await login.async_start("driver@example.com", "secret", method) is None
    assert len(session.calls) == 3
    assert (await login.async_submit_mfa("123456")).access_token == "access"
    submission = session.calls[3]
    assert submission.kwargs["data"] == {
        "csrf": "csrf-value",
        "SelectedMfaMethod": method,
        otp_name: "123456",
        "OtpToken": "otp-token",
    }
    if 'action="/' not in form_attributes:
        assert submission.url.endswith("/AccountMfa/VerifyOtp?flow=test")


@pytest.mark.parametrize(
    "body",
    [
        '<form action="/SelectMethod">'
        '<input type="radio" name="SelectedMfaMethod" value="Sms"></form>',
        '<form action="/Consent"><button>Continue</button></form>',
        '<form action="/verify"><input name="Otp1"><input name="Otp2"></form>',
        '<form action="/verify"><input type="hidden" name="OtpToken"></form>',
        '<html><div id="app"></div></html>',
    ],
)
async def test_unknown_mfa_screen_requires_browser_without_retrying(body: str) -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse("", 302, headers={"Location": "/next?state=private-state"}),
            FakeResponse("", body=body),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(MyQUnsupportedAuthPageError, match=r"HTTP 200 at /next") as error:
        await login.async_start("driver@example.com", "secret", MFA_METHOD_SMS)

    assert "private-state" not in str(error.value)
    assert len(session.calls) == 3


@pytest.mark.parametrize("status", [403, 429, 500])
async def test_http_failure_is_not_an_unsupported_mfa_screen(status: int) -> None:
    session = FakeSession(
        request_responses=[FakeResponse("", body=LOGIN_HTML), FakeResponse("", status, "Failed")]
    )
    login = MyQLoginSession(cast(ClientSession, session))

    with pytest.raises(MyQApiError) as error:
        await login.async_start("driver@example.com", "secret", MFA_METHOD_SMS)

    assert not isinstance(error.value, MyQUnsupportedAuthPageError)


@pytest.mark.parametrize(
    ("body", "error_type"),
    [
        ('<form action="/next"><button>Continue</button></form>', MyQUnsupportedAuthPageError),
        ("<html>Verify you are human</html>", MyQCloudflareChallengeError),
    ],
)
async def test_new_screen_after_mfa_requires_browser(
    body: str, error_type: type[MyQApiError | MyQCloudflareChallengeError]
) -> None:
    session = FakeSession(
        request_responses=[
            FakeResponse("", body=LOGIN_HTML),
            FakeResponse("", body=_mfa_html("Email")),
            FakeResponse("", body=body),
        ]
    )
    login = MyQLoginSession(cast(ClientSession, session))
    await login.async_start("driver@example.com", "secret", MFA_METHOD_EMAIL)

    with pytest.raises(error_type):
        await login.async_submit_mfa("123456")
