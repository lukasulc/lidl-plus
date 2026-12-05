"""Tests for command-line behavior."""

from datetime import datetime, timezone

from lidlplus import __main__ as cli
from lidlplus.__main__ import _available_coupon, _save_refresh_token


class FakeApi:
    refresh_token = "rotated-refresh-token"
    credential_token = "rotated-refresh-token"
    country = "AT"


def test_get_password_masks_input_on_python_314_or_newer(monkeypatch):
    calls = []

    def fake_getpass(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return "password"

    monkeypatch.setattr(cli.sys, "version_info", (3, 14))
    monkeypatch.setattr(cli, "getpass", fake_getpass)

    assert cli._get_password("Password: ") == "password"
    assert calls == [("Password: ", {"echo_char": "*"})]


def test_get_password_keeps_older_python_compatibility(monkeypatch):
    calls = []

    def fake_getpass(prompt):
        calls.append(prompt)
        return "password"

    monkeypatch.setattr(cli.sys, "version_info", (3, 13))
    monkeypatch.setattr(cli, "getpass", fake_getpass)

    assert cli._get_password("Password: ") == "password"
    assert calls == ["Password: "]


def test_available_coupon_handles_zulu_dates():
    coupon = {
        "isActivated": False,
        "validity": {
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-12-31T23:59:59Z",
        },
    }

    assert _available_coupon(coupon, datetime(2026, 9, 24, tzinfo=timezone.utc))


def test_available_coupon_rejects_activated_or_expired():
    now = datetime(2026, 9, 24, tzinfo=timezone.utc)
    assert not _available_coupon({"isActivated": True}, now)
    assert not _available_coupon(
        {
            "isActivated": False,
            "validity": {"end": "2026-01-01T00:00:00+00:00"},
        },
        now,
    )


def test_refresh_token_is_saved_with_private_permissions(tmp_path):
    token_file = tmp_path / "config" / "refresh_token"

    _save_refresh_token(FakeApi(), token_file)

    assert token_file.read_text(encoding="utf-8") == "rotated-refresh-token\n"
    assert token_file.stat().st_mode & 0o777 == 0o600


def test_default_token_file_is_country_specific():
    assert cli._country_token_file({}, "AT") == cli.DEFAULT_TOKEN_FILE
    assert cli._country_token_file({}, "PL") == cli.TOKEN_DIRECTORY / "pl_auth_token"


def test_explicit_token_file_is_used_for_any_country(tmp_path):
    token_file = tmp_path / "shared_token"

    assert cli._country_token_file({"token_file": token_file}, "PL") == token_file


def test_refresh_token_cli_argument_is_rejected(monkeypatch):
    monkeypatch.setattr(
        cli.sys,
        "argv",
        ["lidl-plus", "--refresh-token", "secret-token", "receipt"],
    )

    try:
        cli.get_arguments()
    except SystemExit:
        pass
    else:
        raise AssertionError("Expected the rejected argument to exit")


def test_auth_can_explicitly_request_refresh_token_output(monkeypatch):
    monkeypatch.setattr(
        cli.sys, "argv", ["lidl-plus", "auth", "--show-refresh-token"]
    )

    assert cli.get_arguments()["show_refresh_token"] is True


def test_auth_saves_but_does_not_print_refresh_token_by_default(
    monkeypatch, capsys, tmp_path
):
    token_file = tmp_path / "refresh_token"
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: FakeApi())

    cli.authenticate({"token_file": token_file, "show_refresh_token": False})

    assert token_file.read_text(encoding="utf-8") == "rotated-refresh-token\n"
    assert "rotated-refresh-token" not in capsys.readouterr().out


def test_auth_prints_refresh_token_only_when_requested(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: FakeApi())

    cli.authenticate(
        {"token_file": tmp_path / "refresh_token", "show_refresh_token": True}
    )

    assert capsys.readouterr().out == "rotated-refresh-token\n"
