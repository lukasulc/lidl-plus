"""Tests for browser authentication helpers."""

import json

import pytest
from selenium.webdriver.common.by import By

from lidlplus.browser_auth import (
    BrowserLoginOptions,
    LoginCredentials,
    _BrowserLogin,
    _fill_password,
    _performance_urls,
    _reject_optional_cookies,
    _raise_login_error,
    _submit_form,
)
from lidlplus.exceptions import LoginError


class FakeBrowser:
    def get_log(self, log_type):
        assert log_type == "performance"
        return [
            {
                "message": json.dumps(
                    {
                        "message": {
                            "params": {
                                "request": {"url": "https://accounts.lidl.com/connect/authorize"},
                                "response": {
                                    "url": "https://accounts.lidl.com/connect/authorize/callback",
                                    "headers": {"Location": "com.lidlplus.app://callback?code=authorization-code"},
                                },
                            }
                        }
                    }
                )
            }
        ]


class FakeButton:
    def __init__(self):
        self.clicked = False

    def click(self):
        self.clicked = True


class FakeCookieButton(FakeButton):
    def __init__(self, text, displayed=True):
        super().__init__()
        self.text = text
        self.displayed = displayed

    def is_displayed(self):
        return self.displayed


class FakeTextElement:
    def __init__(self, text):
        self.text = text

    def is_displayed(self):
        return True


class FakePasswordInput:
    def __init__(self):
        self.value = None

    def send_keys(self, value):
        self.value = value


class FakeForm:
    def __init__(self, button):
        self.button = button

    def find_element(self, by, selector):
        assert (by, selector) == (By.CSS_SELECTOR, 'button[type="submit"]')
        return self.button


class FakeInput:
    def __init__(self, form):
        self.form = form

    def find_element(self, by, selector):
        assert (by, selector) == (By.XPATH, "./ancestor::form")
        return self.form


class FakeWait:
    def __init__(self, elements):
        self.elements = elements
        self.locators = []

    def until(self, locator):
        self.locators.append(locator)
        return self.elements[locator]


def test_performance_urls_include_redirect_location():
    assert _performance_urls(FakeBrowser()) == [
        "https://accounts.lidl.com/connect/authorize",
        "https://accounts.lidl.com/connect/authorize/callback",
        "com.lidlplus.app://callback?code=authorization-code",
    ]


def test_performance_urls_support_browsers_without_log_api():
    class FirefoxLikeBrowser:
        pass

    assert _performance_urls(FirefoxLikeBrowser()) == []


def test_reject_optional_cookies_prefers_reject_button():
    accept = FakeCookieButton("Akceptuję")
    reject = FakeCookieButton("Odrzuć")

    class Browser:
        def find_elements(self, by, selector):
            assert by == By.CSS_SELECTOR
            if selector == '[data-testid="cookie-banner-reject-btn"]':
                return []
            assert selector == "button"
            return [accept, reject]

    assert _reject_optional_cookies(Browser())
    assert not accept.clicked
    assert reject.clicked


def test_reject_optional_cookies_uses_lidl_consent_button():
    reject = FakeCookieButton("ODRZUĆ")

    class Browser:
        def find_elements(self, by, selector):
            assert (by, selector) == (
                By.CSS_SELECTOR,
                '[data-testid="cookie-banner-reject-btn"]',
            )
            return [reject]

    assert _reject_optional_cookies(Browser())
    assert reject.clicked


def test_access_denied_page_is_reported_as_such():
    class Browser:
        def find_elements(self, by, selector):
            return [FakeTextElement("You don't have permission to access this server")] if selector == "body" else []

    with pytest.raises(LoginError, match="Lidl denied the automated browser request"):
        _raise_login_error(Browser(), inspect_page=True)


def test_submit_form_finds_button_from_input_ancestor():
    button = FakeButton()

    _submit_form(FakeInput(FakeForm(button)))

    assert button.clicked


def test_fill_password_uses_current_primary_button(monkeypatch):
    password_input = FakePasswordInput()
    button = FakeButton()
    password_locator = (By.CSS_SELECTOR, '[data-testid="login-input-password"]')
    submit_locator = (By.CSS_SELECTOR, '[data-testid="button-primary"]')
    wait = FakeWait({password_locator: password_input, submit_locator: button})
    monkeypatch.setattr(
        "lidlplus.browser_auth.expected_conditions.element_to_be_clickable",
        lambda locator: locator,
    )

    _fill_password(wait, "password")

    assert wait.locators == [password_locator, submit_locator]
    assert password_input.value == "password"
    assert button.clicked


def test_browser_login_visits_initial_url_before_login_url(monkeypatch):
    class Browser:
        def __init__(self):
            self.visited = []
            self.current_url = ""

        def get(self, url):
            self.visited.append(url)
            self.current_url = url

        def find_elements(self, by, selector):
            return []

        def quit(self):
            pass

    browser = Browser()
    monkeypatch.setattr("lidlplus.browser_auth._create_browser", lambda headless: browser)
    monkeypatch.setattr(_BrowserLogin, "_fill_credentials", lambda self: None)
    monkeypatch.setattr(_BrowserLogin, "_wait_for_code", lambda self: "authorization-code")
    login = _BrowserLogin(
        "https://accounts.lidl.com/authorize",
        LoginCredentials("user@example.com", "password", "e"),
        lambda url: None,
        BrowserLoginOptions(),
        initial_url="https://www.lidl.pl/mla",
    )

    assert login.run() == "authorization-code"
    assert browser.visited == [
        "https://www.lidl.pl/mla",
        "https://accounts.lidl.com/authorize",
    ]


def test_browser_login_can_continue_from_initial_redirect_without_replacing_url(monkeypatch):
    class Browser:
        def __init__(self):
            self.visited = []
            self.current_url = ""

        def get(self, url):
            self.visited.append(url)
            self.current_url = url

        def quit(self):
            pass

    browser = Browser()
    monkeypatch.setattr("lidlplus.browser_auth._create_browser", lambda headless: browser)
    monkeypatch.setattr(_BrowserLogin, "_handle_cookie_consent", lambda self: False)
    monkeypatch.setattr(_BrowserLogin, "_fill_credentials", lambda self: None)
    monkeypatch.setattr(_BrowserLogin, "_wait_for_code", lambda self: "authorization-code")
    login = _BrowserLogin(
        None,
        LoginCredentials("user@example.com", "password", "e"),
        lambda url: None,
        BrowserLoginOptions(),
        initial_url="https://www.lidl.pl/mla/",
    )

    assert login.run() == "authorization-code"
    assert browser.visited == ["https://www.lidl.pl/mla/"]


def test_browser_login_clicks_account_link_from_homepage(monkeypatch):
    events = []

    class AccountLink:
        def click(self):
            events.append("click account link")
            browser.current_url = (
                "https://accounts.lidl.com/Account/Login?ReturnUrl=..."
            )

    class Browser:
        current_url = ""

        def get(self, url):
            events.append(f"navigate {url}")
            self.current_url = url

        def quit(self):
            pass

    class Wait:
        def __init__(self, driver, timeout):
            assert driver is browser
            assert timeout == 60

        def until(self, locator):
            assert locator == ("css selector", 'a[href="/mla/"]')
            return AccountLink()

    browser = Browser()
    monkeypatch.setattr(
        "lidlplus.browser_auth._create_browser", lambda headless: browser
    )
    monkeypatch.setattr("lidlplus.browser_auth.WebDriverWait", Wait)
    monkeypatch.setattr(
        "lidlplus.browser_auth.expected_conditions.element_to_be_clickable",
        lambda locator: locator,
    )
    monkeypatch.setattr(
        _BrowserLogin,
        "_handle_cookie_consent",
        lambda self: events.append("handle cookies"),
    )
    monkeypatch.setattr(
        _BrowserLogin,
        "_fill_credentials",
        lambda self: events.append("fill credentials"),
    )
    monkeypatch.setattr(
        _BrowserLogin, "_wait_for_code", lambda self: "authorization-code"
    )
    login = _BrowserLogin(
        None,
        LoginCredentials("user@example.com", "password", "e"),
        lambda url: events.append(f"inspect {url}"),
        BrowserLoginOptions(),
        initial_url="https://www.lidl.pl/",
        initial_link_selector='a[href="/mla/"]',
    )

    assert login.run() == "authorization-code"
    assert events == [
        "navigate https://www.lidl.pl/",
        "handle cookies",
        "click account link",
        "handle cookies",
        "inspect https://accounts.lidl.com/Account/Login?ReturnUrl=...",
        "handle cookies",
        "fill credentials",
    ]


def test_browser_login_rejects_cookies_before_filling_credentials(monkeypatch):
    events = []
    accept = FakeCookieButton("AKCEPTUJĘ")
    reject = FakeCookieButton("ODRZUĆ")

    class Browser:
        current_url = ""

        def get(self, url):
            events.append(("navigate", url))
            self.current_url = url

        def find_elements(self, by, selector):
            if reject.clicked:
                return []
            if selector == '[data-testid="cookie-banner-reject-btn"]':
                return [reject]
            return [accept, reject]

        def quit(self):
            pass

    browser = Browser()
    monkeypatch.setattr("lidlplus.browser_auth._create_browser", lambda headless: browser)
    monkeypatch.setattr(
        _BrowserLogin,
        "_fill_credentials",
        lambda self: events.append(("fill_credentials", None)),
    )
    monkeypatch.setattr(_BrowserLogin, "_wait_for_code", lambda self: "authorization-code")
    login = _BrowserLogin(
        None,
        LoginCredentials("user@example.com", "password", "e"),
        lambda url: None,
        BrowserLoginOptions(),
        initial_url="https://www.lidl.pl/mla/",
    )

    assert login.run() == "authorization-code"
    assert events == [
        ("navigate", "https://www.lidl.pl/mla/"),
        ("fill_credentials", None),
    ]
    assert reject.clicked
    assert not accept.clicked


def test_browser_login_returns_requested_cookie_after_authorization(monkeypatch):
    class Browser:
        current_url = "https://www.lidl.pl/user-api/signin-oidc?code=auth-code&state=state"

        def find_elements(self, by, selector):
            return []

        def get_cookies(self):
            return [{"name": "authToken", "value": "cookie-auth-token"}]

        def quit(self):
            pass

    browser = Browser()
    monkeypatch.setattr("lidlplus.browser_auth._create_browser", lambda headless: browser)
    monkeypatch.setattr(_BrowserLogin, "_fill_credentials", lambda self: None)
    login = _BrowserLogin(
        None,
        LoginCredentials("user@example.com", "password", "e"),
        lambda url: "auth-code" if "code=auth-code" in url else None,
        BrowserLoginOptions(),
        cookie_name="authToken",
    )

    assert login.run() == "cookie-auth-token"
