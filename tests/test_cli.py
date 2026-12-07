"""Tests for command-line behavior."""

import json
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


def test_no_arguments_prompts_for_a_command_and_its_arguments(monkeypatch, capsys):
    responses = iter(["2", "--all --limit 5"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())

    args = cli.get_arguments([])

    assert args["command"] == "receipt"
    assert args["all"] is True
    assert args["limit"] == 5
    output = capsys.readouterr().out
    assert "--limit" in output
    assert "--output-dir" in output
    assert "Example: --all --output-dir receipts" in output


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


def test_login_strategy_can_be_selected_from_cli(monkeypatch):
    monkeypatch.setattr(cli.sys, "argv", ["lidl-plus", "auth"])
    assert cli.get_arguments()["login_strategy"] is None

    monkeypatch.setattr(
        cli.sys,
        "argv",
        ["lidl-plus", "--login-strategy", "poland-ecommerce", "auth"],
    )
    assert cli.get_arguments()["login_strategy"] == "poland-ecommerce"

    monkeypatch.setattr(
        cli.sys,
        "argv",
        ["lidl-plus", "--login-strategy", "native", "auth"],
    )
    assert cli.get_arguments()["login_strategy"] == "native"


def test_login_strategy_is_selected_by_country_when_unspecified(monkeypatch):
    instances = []

    class LoginApi:
        @classmethod
        def uses_refresh_token_for(cls, country):
            return country != "PL"

        def __init__(self, language, country):
            self.country = country
            self.login_options = None
            instances.append(self)

        def login(self, login, password, method, **kwargs):
            self.login_options = kwargs

    monkeypatch.setattr(cli, "LidlPlusApi", LoginApi)
    monkeypatch.setattr("builtins.input", lambda prompt: "e")
    for country, expected_strategy in (("PL", "poland-ecommerce"), ("AT", "native")):
        cli.lidl_plus_login(
            {
                "language": country.lower(),
                "country": country,
                "command": "auth",
                "token_file": None,
                "user": "user@example.com",
                "password": "password",
                "2fa": "phone",
                "headless": False,
                "not_accept_legal_terms": False,
                "login_strategy": None,
            }
        )

        api = instances[-1]
        assert api.login_options["auth_strategy"] == expected_strategy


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


def test_save_tickets_writes_individual_json_and_skips_existing_receipts(
    monkeypatch, tmp_path, capsys
):
    class ReceiptApi(FakeApi):
        def __init__(self):
            self.requested_ticket_ids = []

        def tickets(self):
            return [{"id": "existing"}, {"id": "new"}]

        def ticket(self, ticket_id):
            self.requested_ticket_ids.append(ticket_id)
            return {
                "id": ticket_id,
                "htmlPrintedReceipt": f"<p>{ticket_id}</p>",
            }

    api = ReceiptApi()
    output_dir = tmp_path / "receipts"
    output_dir.mkdir()
    (output_dir / "existing.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: api)

    cli.save_tickets(
        {
            "limit": 10,
            "all": True,
            "output_dir": output_dir,
            "token_file": tmp_path / "refresh_token",
        }
    )

    assert api.requested_ticket_ids == ["new"]
    assert (output_dir / "new.json").read_text(encoding="utf-8") == (
        '{\n  "id": "new",\n  "htmlPrintedReceipt": "<p>new</p>"\n}'
    )
    assert (output_dir / "new.html").read_text(encoding="utf-8") == "<p>new</p>"
    history = json.loads((output_dir / "run-history.json").read_text(encoding="utf-8"))
    assert len(history) == 1
    assert history[0]["total_receipts"] == 2
    assert history[0]["receipt_ids"] == ["existing", "new"]
    assert history[0]["fetched_receipt_ids"] == ["new"]
    assert datetime.fromisoformat(history[0]["created_at"]).tzinfo is not None
    assert capsys.readouterr().out == f"Saved receipts to {output_dir}\n"


def test_save_tickets_appends_to_run_history(monkeypatch, tmp_path):
    class ReceiptApi(FakeApi):
        def tickets(self):
            return [{"id": "receipt"}]

        def ticket(self, ticket_id):
            return {"id": ticket_id}

    output_dir = tmp_path / "receipts"
    output_dir.mkdir()
    history_path = output_dir / "run-history.json"
    history_path.write_text('[{"total_receipts": 1}]', encoding="utf-8")
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: ReceiptApi())

    cli.save_tickets(
        {
            "limit": 1,
            "all": False,
            "output_dir": output_dir,
            "token_file": tmp_path / "refresh_token",
        }
    )

    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(history) == 2
    assert history[0] == {"total_receipts": 1}
    assert history[1]["receipt_ids"] == ["receipt"]
