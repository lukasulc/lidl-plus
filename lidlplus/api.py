"""Lidl Plus API client."""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from lidlplus.exceptions import MissingLogin


@dataclass(frozen=True)
class _CountryConfig:
    ticket_api: str | None = None
    coupon_list_url: str | None = None
    coupon_activation_base: str | None = None
    login_url: str | None = None
    token_response_field: str = "access_token"
    uses_refresh_token: bool = True


class LidlPlusApi:
    """Lidl Plus API connector."""

    # pylint: disable=too-many-instance-attributes

    _CLIENT_ID = "LidlPlusNativeClient"
    _POLAND_ECOMMERCE_CLIENT_ID = "PolandEcommerceClient"
    _AUTH_API = "https://accounts.lidl.com"
    _TICKET_API = "https://tickets.lidlplus.com/api/v2"
    _TICKET_V3_API = "https://tickets.lidlplus.com/api/v3"
    _COUPONS_API = "https://coupons.lidlplus.com/app/api"
    _APP = "com.lidlplus.app"
    _OS = "iOs"
    _TIMEOUT = 10
    _TOKEN_LEEWAY = timedelta(seconds=30)
    _APP_VERSION = "17.9.3"
    _COUNTRY_CONFIGS = {
        "PL": _CountryConfig(
            ticket_api="https://www.lidl.pl/mre/api/v1/tickets",
            coupon_list_url="https://www.lidl.pl/prm/api/v1/PL/promotions/",
            coupon_activation_base="https://www.lidl.pl/prm/api/v1/PL/promotions/",
            login_url="https://www.lidl.pl/mla/",
            token_response_field="authToken",
            uses_refresh_token=False,
        )
    }

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def __init__(self, language, country, refresh_token="", app_version=None, session=None, auth_token=""):
        self._login_url = ""
        self._code_verifier = ""
        self._authorization_requests = {}
        self._code_verifiers = {}
        self._oauth_states = {}
        self._authorization_params = {}
        self._auth_strategy = "native"
        self._country = country.upper()
        self._country_config = self._COUNTRY_CONFIGS.get(self._country, _CountryConfig())
        self._refresh_token = refresh_token if self._country_config.uses_refresh_token else ""
        self._expires = None
        self._token = auth_token or (refresh_token if not self._country_config.uses_refresh_token else "")
        self._language = language.lower()
        self._app_version = app_version or self._APP_VERSION
        self._session = session or requests.Session()

    # pylint: enable=too-many-arguments,too-many-positional-arguments

    @property
    def country(self):
        """Return the configured country code."""
        return self._country

    @classmethod
    def uses_refresh_token_for(cls, country):
        """Return whether a country's login uses refresh-token renewal."""
        config = cls._COUNTRY_CONFIGS.get(country.upper(), _CountryConfig())
        return config.uses_refresh_token

    @property
    def refresh_token(self):
        """Return the current refresh token."""
        return self._refresh_token

    @property
    def token(self):
        """Return the current access token."""
        return self._token

    @property
    def auth_token(self):
        """Return the long-lived web token for countries that use one."""
        return self._token if not self._country_config.uses_refresh_token else ""

    @property
    def credential_token(self):
        """Return the token that should be persisted for this country."""
        return self.auth_token or self._refresh_token

    def _register_oauth_client(self):
        if "native" in self._authorization_requests:
            self._auth_strategy = "native"
            return self._authorization_requests["native"]

        self._code_verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(self._code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        self._code_verifiers["native"] = self._code_verifier
        params = {
            "client_id": self._CLIENT_ID,
            "response_type": "code",
            "scope": "openid profile offline_access lpprofile lpapis",
            "redirect_uri": f"{self._APP}://callback",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        self._login_url = f"{self._AUTH_API}/connect/authorize?{urlencode(params)}"
        self._authorization_requests["native"] = self._login_url
        self._auth_strategy = "native"
        return self._login_url

    def _auth(self, payload):
        default_secret = base64.b64encode(f"{self._CLIENT_ID}:secret".encode()).decode()
        response = self._session.post(
            f"{self._AUTH_API}/connect/token",
            headers={
                "Authorization": f"Basic {default_secret}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data=payload,
            timeout=self._TIMEOUT,
        )
        response.raise_for_status()
        tokens = response.json()
        if "expires_in" in tokens:
            self._expires = datetime.now(timezone.utc) + timedelta(seconds=tokens["expires_in"])
        elif self._country_config.uses_refresh_token:
            raise KeyError("expires_in")
        else:
            self._expires = None
        self._token = tokens[self._country_config.token_response_field]
        if self._country_config.uses_refresh_token:
            self._refresh_token = tokens.get("refresh_token", self._refresh_token)
        return tokens

    def _renew_token(self):
        payload = {"refresh_token": self._refresh_token, "grant_type": "refresh_token"}
        return self._auth(payload)

    def _authorization_code(self, code):
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": f"{self._APP}://callback",
            "code_verifier": self._code_verifiers[self._auth_strategy],
        }
        return self._auth(payload)

    @property
    def _register_link(self):
        params = {
            "Country": self._country,
            "language": f"{self._language}-{self._country}",
        }
        return f"{self._register_oauth_client()}&{urlencode(params)}"

    def _register_link_for_strategy(self, strategy):
        if strategy == "native":
            return self._register_link
        if strategy == "poland-ecommerce":
            if self._country != "PL":
                raise ValueError("The Poland e-commerce login strategy is only available for Poland")
            self._auth_strategy = strategy
            self._authorization_params = {}
            self._oauth_states[strategy] = ""
            return None
        raise ValueError(f"Unknown login strategy: {strategy}")

    @staticmethod
    def _extract_authorization_params(candidate_url):
        if not candidate_url:
            return {}
        parsed = urlparse(candidate_url)
        params = {}
        for return_url in parse_qs(parsed.query).get("ReturnUrl", []):
            nested_query = parse_qs(urlparse(return_url).query)
            params.update({key: values[0] for key, values in nested_query.items() if values})
        return params

    @staticmethod
    def _extract_code_from_url(candidate_url, expected_state=None):
        if not candidate_url:
            return None
        parsed = urlparse(candidate_url)
        for values in (parse_qs(parsed.query), parse_qs(parsed.fragment)):
            codes = values.get("code")
            if codes and codes[0]:
                states = values.get("state")
                if expected_state is not None and (not states or not hmac.compare_digest(states[0], expected_state)):
                    raise ValueError("The Poland e-commerce login returned an invalid OAuth state")
                return codes[0]
            for key in ("redirect_uri", "returnUrl", "ReturnUrl"):
                for nested_url in values.get(key, []):
                    if nested_code := LidlPlusApi._extract_code_from_url(nested_url, expected_state):
                        return nested_code
        return None

    def login(self, login, password, method="e", **kwargs):
        """Authenticate through a real browser and store the resulting tokens."""
        auth_strategy = kwargs.get("auth_strategy", "native")
        login_url = self._register_link_for_strategy(auth_strategy)
        try:
            from lidlplus.browser_auth import (  # pylint: disable=import-outside-toplevel
                BrowserLoginOptions,
                LoginCredentials,
                get_authorization_code,
            )
        except ImportError as error:
            from lidlplus.exceptions import WebBrowserException  # pylint: disable=import-outside-toplevel

            raise WebBrowserException(
                'Browser authentication requires the optional dependency: pip install "lidl-plus[auth]"'
            ) from error

        if auth_strategy == "poland-ecommerce":

            def extract_code(candidate_url):
                params = self._extract_authorization_params(candidate_url)
                if params.get("client_id") == self._POLAND_ECOMMERCE_CLIENT_ID:
                    self._authorization_params = params
                    self._oauth_states[auth_strategy] = params.get("state", "")
                expected_state = self._oauth_states[auth_strategy]
                return self._extract_code_from_url(candidate_url, expected_state)

        else:
            extract_code = self._extract_code_from_url

        initial_url = self._country_config.login_url
        initial_link_selector = None
        cookie_name = None
        if auth_strategy == "poland-ecommerce":
            initial_url = "https://www.lidl.pl/"
            initial_link_selector = 'a[href="/mla/"]'
            cookie_name = "authToken"

        login_result = get_authorization_code(
            login_url,
            LoginCredentials(login, password, method),
            extract_code,
            BrowserLoginOptions(
                accept_legal_terms=kwargs.get("accept_legal_terms", True),
                headless=kwargs.get("headless", False),
                timeout=kwargs.get("timeout", 180),
                verify_mode=kwargs.get("verify_mode", "phone"),
                verify_token_func=kwargs.get("verify_token_func"),
            ),
            initial_url=initial_url,
            cookie_name=cookie_name,
            initial_link_selector=initial_link_selector,
        )
        if auth_strategy == "poland-ecommerce":
            self._token = login_result
            self._expires = None
            return {self._country_config.token_response_field: login_result}
        return self._authorization_code(login_result)

    def _default_headers(self):
        now = datetime.now(timezone.utc)
        if self._refresh_token and (
            not self._token or self._expires is None or now + self._TOKEN_LEEWAY >= self._expires
        ):
            self._renew_token()
        if not self._token:
            raise MissingLogin("You need to login!")
        return {
            "Authorization": f"Bearer {self._token}",
            "App-Version": self._app_version,
            "Operating-System": self._OS,
            "App": "com.lidl.eci.lidl.plus",
            "Accept-Language": self._language,
        }

    def _request(self, method, url, **kwargs):
        headers = {**self._default_headers(), **kwargs.pop("headers", {})}
        response = self._session.request(
            method,
            url,
            headers=headers,
            timeout=self._TIMEOUT,
            **kwargs,
        )
        response.raise_for_status()
        return response

    def _build_request_params(self, page_number, only_favorite):
        pageNumberStr = "pageNumber" if self._country != "PL" else "page"
        params = {"country": self._country, pageNumberStr: page_number}
        if only_favorite:
            params["onlyFavorite"] = only_favorite
        return params

    def tickets(self, only_favorite=False):
        """Return all receipt summaries, following the API pagination."""
        url = self._country_config.ticket_api or f"{self._TICKET_API}/{self._country}/tickets"
        tickets = []
        page_number = 1
        while True:
            page = self._request(
                "GET",
                url,
                params=self._build_request_params(page_number, only_favorite),
            ).json()
            if isinstance(page, list):
                return page
            page_tickets = page.get("tickets", page.get("items", []))
            tickets.extend(page_tickets)
            if not page_tickets or len(tickets) >= page.get("totalCount", len(tickets)):
                break
            page_number += 1
        return tickets

    def ticket(self, ticket_id):
        """Return full data for one receipt."""
        url = (
            f"{self._country_config.ticket_api}/{ticket_id}?country=PL&languageCode=pl-PL"
            if self._country_config.ticket_api
            else f"{self._TICKET_API}/{self._country}/tickets/{ticket_id}"
        )
        try:
            return self._request("GET", url).json()
        except requests.HTTPError:
            if self._country_config.ticket_api:
                raise
            fallback = f"{self._TICKET_V3_API}/{self._country}/tickets/{ticket_id}"
            return self._request("GET", fallback).json()

    def coupon_promotions_v1(self):
        """Return the older single-section coupon list."""
        url = f"{self._COUPONS_API}/v1/promotionslist"
        return self._request("GET", url, headers={"Country": self._country}).json()

    def activate_coupon_promotion_v1(self, promotion_id):
        """Activate a coupon using its coupon ID."""
        return self.activate_coupon(promotion_id)

    def coupons(self):
        """Return the current sectioned coupon list."""
        url = self._country_config.coupon_list_url or f"{self._COUPONS_API}/v2/promotionslist"
        return self._request("GET", url, headers={"Country": self._country}).json()

    def activate_coupon(self, coupon_id):
        """Activate a coupon using its coupon ID."""
        url = (
            f"{self._country_config.coupon_activation_base}{coupon_id}/activation"
            if self._country_config.coupon_activation_base
            else f"{self._COUPONS_API}/v1/promotions/{coupon_id}/activation"
        )
        return self._request("POST", url, headers={"Country": self._country}).text

    def deactivate_coupon(self, coupon_id):
        """Deactivate a coupon using its coupon ID."""
        url = (
            f"{self._country_config.coupon_activation_base}{coupon_id}/activation"
            if self._country_config.coupon_activation_base
            else f"{self._COUPONS_API}/v1/promotions/{coupon_id}/activation"
        )
        return self._request("DELETE", url, headers={"Country": self._country}).text
