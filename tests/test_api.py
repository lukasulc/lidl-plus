"""Tests for the Lidl Plus API client."""

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
import requests

from lidlplus import LidlPlusApi


class FakeResponse:
    def __init__(self, payload=None, status_code=200, text=""):
        self.payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _respond(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        return self._respond("POST", url, **kwargs)

    def request(self, method, url, **kwargs):
        return self._respond(method, url, **kwargs)


def authenticated_api(responses):
    session = FakeSession(responses)
    api = LidlPlusApi("de", "at", session=session)
    api._token = "access-token"
    api._expires = datetime.now(timezone.utc) + timedelta(hours=1)
    return api, session


def test_oauth_url_uses_pkce_and_registration_context():
    api = LidlPlusApi("de", "at")

    parsed = urlparse(api._register_link)
    query = parse_qs(parsed.query)

    assert parsed.path == "/connect/authorize"
    assert query["client_id"] == ["LidlPlusNativeClient"]
    assert query["redirect_uri"] == ["com.lidlplus.app://callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid profile offline_access lpprofile lpapis"]
    assert query["Country"] == ["AT"]
    assert query["language"] == ["de-AT"]
    assert 43 <= len(api._code_verifier) <= 128


def test_poland_ecommerce_redirect_params_are_read_from_site_url():
    api = LidlPlusApi("pl", "PL")

    query = {
        "country_code": "PL",
        "response_type": "code",
        "client_id": "PolandEcommerceClient",
        "scope": "openid profile Lidl.Authentication offline_access",
        "state": "oauth-state",
        "redirect_uri": "https://www.lidl.pl/user-api/signin-oidc",
        "nonce": "oauth-nonce",
        "code_challenge": "pkce-challenge",
        "code_challenge_method": "S256",
        "step": "login",
        "language": "pl-PL",
        "transaction_id": "db4b7eff-4d54-4b75-9a6d-195df8047c80",
    }
    return_url = f"/connect/authorize/callback?{urlencode(query)}"
    url = f"https://accounts.lidl.com/Account/Login?{urlencode({'ReturnUrl': return_url})}#login"

    assert api._extract_authorization_params(url) == query
    assert api._register_link_for_strategy("poland-ecommerce") is None


def test_poland_ecommerce_login_starts_from_homepage_account_link(monkeypatch):
    api = LidlPlusApi("pl", "PL")
    browser_call = {}

    def fake_get_authorization_code(
        login_url,
        credentials,
        extract_code,
        options,
        initial_url=None,
        cookie_name=None,
        initial_link_selector=None,
    ):
        browser_call["login_url"] = login_url
        browser_call["initial_url"] = initial_url
        browser_call["cookie_name"] = cookie_name
        browser_call["initial_link_selector"] = initial_link_selector
        return "cookie-auth-token"

    monkeypatch.setattr(
        "lidlplus.browser_auth.get_authorization_code", fake_get_authorization_code
    )
    monkeypatch.setattr(api, "_authorization_code", lambda code: code)

    result = api.login("user@example.com", "password", auth_strategy="poland-ecommerce")

    assert result == {"authToken": "cookie-auth-token"}
    assert browser_call["initial_url"] == "https://www.lidl.pl/"
    assert browser_call["login_url"] is None
    assert browser_call["cookie_name"] == "authToken"
    assert browser_call["initial_link_selector"] == 'a[href="/mla/"]'
    assert api.credential_token == "cookie-auth-token"


def test_poland_ecommerce_login_strategy_is_restricted_to_poland():
    api = LidlPlusApi("en", "GB")

    with pytest.raises(ValueError, match="only available for Poland"):
        api._register_link_for_strategy("poland-ecommerce")


def test_poland_ecommerce_authorization_code_requires_matching_state():
    callback = "https://www.lidl.pl/user-api/signin-oidc?code=auth-code&state=expected-state"

    assert LidlPlusApi._extract_code_from_url(callback, "expected-state") == "auth-code"
    with pytest.raises(ValueError, match="invalid OAuth state"):
        LidlPlusApi._extract_code_from_url(callback, "different-state")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("com.lidlplus.app://callback?code=plain", "plain"),
        ("https://accounts.lidl.com/callback#code=fragment", "fragment"),
        (
            "https://accounts.lidl.com/login?returnUrl=" "com%3A%2F%2Flidlplus.app%2Fcallback%3Fcode%3Dnested",
            "nested",
        ),
        ("https://accounts.lidl.com/login?error=denied", None),
    ],
)
def test_extract_authorization_code(url, expected):
    assert LidlPlusApi._extract_code_from_url(url) == expected


def test_refresh_token_rotation_and_current_headers():
    session = FakeSession(
        [
            FakeResponse(
                {
                    "access_token": "new-access",
                    "refresh_token": "new-refresh",
                    "expires_in": 3600,
                }
            )
        ]
    )
    api = LidlPlusApi("en", "gb", refresh_token="old-refresh", session=session)

    headers = api._default_headers()

    assert headers["Authorization"] == "Bearer new-access"
    assert headers["App-Version"] == "17.9.3"
    assert api.refresh_token == "new-refresh"
    assert session.calls[0][2]["data"] == {
        "refresh_token": "old-refresh",
        "grant_type": "refresh_token",
    }


def test_refresh_response_can_omit_refresh_token():
    session = FakeSession([FakeResponse({"access_token": "new-access", "expires_in": 3600})])
    api = LidlPlusApi("en", "gb", refresh_token="existing-refresh", session=session)

    api._default_headers()

    assert api.refresh_token == "existing-refresh"


def test_poland_auth_token_is_used_without_refreshing():
    session = FakeSession([FakeResponse({"authToken": "polish-auth-token"})])
    api = LidlPlusApi("pl", "PL", session=session)

    api._auth({"grant_type": "authorization_code"})
    headers = api._default_headers()

    assert headers["Authorization"] == "Bearer polish-auth-token"
    assert api.auth_token == "polish-auth-token"
    assert api.refresh_token == ""
    assert api.credential_token == "polish-auth-token"
    assert len(session.calls) == 1


def test_saved_poland_auth_token_is_not_treated_as_refresh_token():
    session = FakeSession([])
    api = LidlPlusApi("pl", "PL", "saved-auth-token", session=session)

    assert api._default_headers()["Authorization"] == "Bearer saved-auth-token"
    assert session.calls == []


def test_tickets_follows_pagination_without_extra_request():
    api, session = authenticated_api(
        [
            FakeResponse({"tickets": [{"id": "one"}], "totalCount": 2, "size": 1}),
            FakeResponse({"tickets": [{"id": "two"}], "totalCount": 2, "size": 1}),
        ]
    )

    assert api.tickets() == [{"id": "one"}, {"id": "two"}]
    assert [call[2]["params"]["pageNumber"] for call in session.calls] == [1, 2]
    assert all(call[2]["params"]["onlyFavorite"] == "false" for call in session.calls)


def test_ticket_uses_v3_when_v2_detail_fails():
    api, session = authenticated_api(
        [
            FakeResponse(status_code=404),
            FakeResponse({"id": "receipt", "htmlPrintedReceipt": "<html />"}),
        ]
    )

    detail = api.ticket("receipt")

    assert detail["id"] == "receipt"
    assert "/api/v2/AT/tickets/receipt" in session.calls[0][1]
    assert "/api/v3/AT/tickets/receipt" in session.calls[1][1]


def test_coupon_calls_use_current_routes_and_country_header():
    api, session = authenticated_api(
        [
            FakeResponse({"sections": []}),
            FakeResponse(text=""),
            FakeResponse(text=""),
        ]
    )

    assert api.coupons() == {"sections": []}
    assert api.activate_coupon("coupon-id") == ""
    assert api.deactivate_coupon("coupon-id") == ""

    assert session.calls[0][1].endswith("/app/api/v2/promotionslist")
    assert session.calls[1][1].endswith("/app/api/v1/promotions/coupon-id/activation")
    assert session.calls[2][1].endswith("/app/api/v1/promotions/coupon-id/activation")
    assert [call[0] for call in session.calls] == ["GET", "POST", "DELETE"]
    assert all(call[2]["headers"]["Country"] == "AT" for call in session.calls)


def test_poland_receipt_and_coupon_calls_use_authenticated_web_routes():
    session = FakeSession(
        [
            FakeResponse([{"id": "receipt"}]),
            FakeResponse({"id": "receipt"}),
            FakeResponse({"promotions": []}),
        ]
    )
    api = LidlPlusApi("pl", "PL", "polish-auth-token", session=session)

    assert api.tickets() == [{"id": "receipt"}]
    assert api.ticket("receipt") == {"id": "receipt"}
    assert api.coupons() == {"promotions": []}

    assert [call[1] for call in session.calls] == [
        "https://www.lidl.pl/mre/api/v1/tickets",
        "https://www.lidl.pl/mre/api/v1/tickets/receipt",
        "https://www.lidl.pl/prm/api/v1/PL/promotions/",
    ]
    assert all(call[2]["headers"]["Authorization"] == "Bearer polish-auth-token" for call in session.calls)
