"""Tests for command-line behavior."""

import io
import json
from datetime import datetime
from pathlib import Path

import pytest

from lidlplus import __main__ as cli
from lidlplus.cli import cli_prompts
from lidlplus.__main__ import _save_refresh_token
from lidlplus.cli.cli_accounts import AccountConfig, AccountProfile


@pytest.fixture
def isolated_account_storage(monkeypatch, tmp_path):
    directory = tmp_path / "config" / "lidl-plus"
    monkeypatch.setattr(cli, "TOKEN_DIRECTORY", directory)
    monkeypatch.setattr(cli, "DEFAULT_TOKEN_FILE", directory / "refresh_token")
    return directory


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
    responses = iter(["3", "--all --limit 5"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())

    args = cli.get_arguments([])

    assert args["command"] == "receipt"
    assert args["all"] is True
    assert args["limit"] == 5
    output = capsys.readouterr().out
    assert "--limit" in output
    assert "--output-dir" in output
    assert "2. account - manage account data" in output
    assert "Example: --all --output-dir receipts" in output


def test_command_specific_help_arguments_are_parsed_after_command():
    args = cli.get_arguments(["receipt", "--country", "AT", "--language", "de", "--limit", "3"])

    assert args["country"] == "AT"
    assert args["language"] == "de"
    assert args["limit"] == 3


@pytest.mark.parametrize("option", ["--receipt-id", "--id"])
def test_receipt_id_option_is_parsed(option):
    args = cli.get_arguments(["receipt", option, "receipt-123"])

    assert args["receipt_id"] == "receipt-123"


def test_numbered_selection_fallback(monkeypatch, capsys):
    responses = iter(["10"])
    monkeypatch.setattr(cli.sys, "stdin", type("Pipe", (), {"isatty": lambda self: False})())
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))

    assert cli._select_option("Choose:", [str(index) for index in range(1, 11)]) == "10"
    assert "10. 10" in capsys.readouterr().out


@pytest.mark.parametrize(
    "keys, choices, expected, more_keys_available",
    [
        ([b"2"], ["first", "second"], "second", False),
        ([b"1", b"0"], [str(index) for index in range(1, 11)], "10", True),
    ],
)
def test_tty_number_selection_returns_immediately_without_number_output(
    monkeypatch, keys, choices, expected, more_keys_available
):
    class TerminalInput:
        def isatty(self):
            return True

        def fileno(self):
            return 17

    class TerminalOutput(io.StringIO):
        def isatty(self):
            return True

    output = TerminalOutput()
    monkeypatch.setattr(cli.sys, "stdin", TerminalInput())
    monkeypatch.setattr(cli.sys, "stdout", output)
    monkeypatch.setattr("termios.tcgetattr", lambda file_descriptor: [])
    monkeypatch.setattr("termios.tcsetattr", lambda *args: None)
    monkeypatch.setattr("tty.setcbreak", lambda file_descriptor: None)
    reads = []
    remaining_keys = iter(keys)

    def read_key(file_descriptor, size):
        reads.append((file_descriptor, size))
        return next(remaining_keys)

    monkeypatch.setattr(cli.os, "read", read_key)
    monkeypatch.setattr(
        cli_prompts.select,
        "select",
        lambda *args: ([17] if more_keys_available else []),
    )

    assert cli._select_option("Choose:", choices, message="Changed language to 'fr'.") == expected
    assert reads == [(17, 1)] * len(keys)
    assert "Number:" not in output.getvalue()
    rendered = output.getvalue()
    selected_option = "10. 10" if len(choices) == 10 else "2. second"
    assert rendered.index(selected_option) < rendered.index("Changed language to 'fr'.")
    assert rendered.index("Changed language to 'fr'.") < rendered.index("Use arrows to navigate")


def test_back_selection_returns_without_applying(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", type("Pipe", (), {"isatty": lambda self: False})())
    monkeypatch.setattr("builtins.input", lambda prompt: "back")

    assert cli._select_option("Choose:", ["apply", "exit"]) is None
    assert "backspace" in capsys.readouterr().out.lower()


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
    monkeypatch.setattr(cli.sys, "argv", ["lidl-plus", "auth", "--show-refresh-token"])

    assert cli.get_arguments()["show_refresh_token"] is True


def test_account_argument_is_accepted_before_or_after_command(monkeypatch):
    assert cli.get_arguments(["--account", "alice", "receipt"])["account"] == "alice"
    assert cli.get_arguments(["receipt", "--account", "alice"])["account"] == "alice"
    assert cli.get_arguments(["auth", "--account", "alice"])["account"] == "alice"


def test_cli_exposes_account_creation_update_delete_and_token_options():
    args = cli.get_arguments(
        [
            "auth",
            "--account",
            "new",
            "--name",
            "personal",
            "--token",
            "secret",
            "--country",
            "AT",
            "--language",
            "de",
        ]
    )
    assert args["account"] == "new"
    assert args["name"] == "personal"
    assert args["token"] == "secret"
    assert args["country"] == "AT"
    assert args["language"] == "de"
    assert cli.get_arguments(["auth", "--account", "personal", "--delete"])["delete"]
    assert "new_name" not in cli.get_arguments(["auth", "--account", "personal"])
    with pytest.raises(SystemExit):
        cli.get_arguments(["auth", "--new-name", "household"])
    account_args = cli.get_arguments(["account", "set-token", "personal", "--country", "AT", "--token", "secret"])
    assert account_args["account_command"] == "set-token"
    assert account_args["country"] == "AT"
    assert cli.get_arguments(
        ["account", "create", "personal", "--language", "de", "--country", "AT"]
    )["account_command"] == "create"
    assert cli.get_arguments(["account", "set-language", "personal", "en"])["language"] == "en"
    assert cli.get_arguments(["account", "set-country", "personal", "PL"])["country"] == "PL"
    assert cli.COMMANDS["account"] == "manage account data"
    assert cli.get_arguments(["account"])["account_command"] is None


def test_account_selection_excludes_guest_for_auth_and_includes_it_for_other_commands(
    monkeypatch, isolated_account_storage
):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    observed = {}
    choices_returned = iter(["new", "guest"])

    def select(prompt, choices, default=None):
        observed["choices"] = choices
        observed["default"] = default
        return next(choices_returned)

    monkeypatch.setattr(cli, "_select_option", select)

    assert cli._select_account({"command": "auth"}) == "new"
    assert observed["choices"] == ["new", "alice (default)", "bob"]
    assert observed["default"] == "alice (default)"
    assert cli._select_account({"command": "receipt"}) == "guest"
    assert observed["choices"] == ["guest", "alice (default)", "bob"]


def test_new_account_selection_is_rejected_outside_auth():
    with pytest.raises(ValueError, match="only available for authentication"):
        cli._select_account({"command": "receipt", "account": "new"})


def test_auth_rejects_guest_and_implicit_default():
    with pytest.raises(ValueError, match="requires a saved account"):
        cli._select_account({"command": "auth", "account": "guest"})
    with pytest.raises(ValueError, match="not registered"):
        cli._select_account({"command": "auth", "account": "default"})


def test_account_tokens_use_separate_files_and_register_the_first_default(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})

    config = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))
    alice_token = cli._account_token_file({}, "AT", "alice")
    bob_token = cli._account_token_file({}, "AT", "bob")
    assert config["default"] == "alice"
    assert alice_token != bob_token
    assert alice_token.read_text(encoding="utf-8") == "rotated-refresh-token\n"
    assert bob_token.read_text(encoding="utf-8") == "rotated-refresh-token\n"
    assert cli._account_name({"command": "receipt"}) == "alice"
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("save_method", ["refresh", "token"])
def test_custom_auth_token_filename_still_sets_first_saved_account_as_default(isolated_account_storage, save_method):
    token_file = isolated_account_storage / "personal_auth_token"
    args = {"account": "personal", "token_file": token_file}

    if save_method == "refresh":
        cli._save_account_refresh_token(FakeApi(), args)
    else:
        cli._save_token_value("pasted-token", "AT", "personal", args)

    assert cli._load_accounts().default == "personal"


def test_default_picker_marks_current_default_as_a_label(monkeypatch, isolated_account_storage):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})
    observed = {}

    def select(prompt, choices, default=None):
        observed["choices"] = choices
        observed["default"] = default
        return "bob"

    monkeypatch.setattr(cli, "_select_option", select)

    assert cli._select_saved_account("Choose the new default account:") == "bob"
    assert observed["choices"] == ["alice (default)", "bob"]
    assert observed["default"] == "alice (default)"


def test_unregistered_default_token_file_is_not_an_account_token(isolated_account_storage):
    isolated_account_storage.mkdir(parents=True)
    cli.DEFAULT_TOKEN_FILE.write_text("unregistered-token\n", encoding="utf-8")

    assert cli._select_account({"command": "receipt"}) == "guest"
    assert cli._stored_refresh_token({"command": "receipt", "country": "AT"}) == ""


def test_unregistered_default_account_entry_is_not_migrated(isolated_account_storage):
    isolated_account_storage.mkdir(parents=True)
    (isolated_account_storage / "accounts.json").write_text(
        json.dumps(
            {
                "default": "default",
                "accounts": {"default": {"tokens": {"AT": str(cli.DEFAULT_TOKEN_FILE)}}},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Invalid account entry"):
        cli._load_accounts()


def test_account_config_round_trips_typed_profiles_and_persisted_json(isolated_account_storage):
    config = AccountConfig(
        default="personal",
        accounts={
            "personal": AccountProfile(
                tokens={"AT": "/tokens/at", "PL": "/tokens/pl"},
                language="de",
                country="AT",
            ),
            "secondary": AccountProfile(),
        },
    )

    cli._account_store().save(config)
    loaded = cli._load_accounts()
    persisted = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))

    assert loaded == config
    assert persisted == {
        "default": "personal",
        "accounts": {
            "personal": {
                "language": "de",
                "country": "AT",
                "tokens": {"AT": "/tokens/at", "PL": "/tokens/pl"},
            },
            "secondary": {"tokens": {}},
        },
    }


def test_account_config_rejects_unknown_profile_fields(isolated_account_storage):
    isolated_account_storage.mkdir(parents=True)
    (isolated_account_storage / "accounts.json").write_text(
        json.dumps(
            {
                "default": "personal",
                "accounts": {"personal": {"tokens": {}, "notes": "unexpected"}},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unknown account fields for 'personal': notes"):
        cli._load_accounts()


def test_backing_out_of_auth_account_actions_does_not_change_account(monkeypatch, isolated_account_storage):
    cli._save_account_refresh_token(FakeApi(), {"account": "personal"})
    monkeypatch.setattr(cli, "_select_option", lambda prompt, choices, default=None: None)

    assert cli._auth_account_actions("personal", {}) is None
    assert "personal" in cli._load_accounts().accounts


def test_selected_account_uses_its_registered_token(isolated_account_storage):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})
    token_file = cli._account_token_file({"account": "bob"}, "AT", "bob")
    token_file.write_text("bob-token\n", encoding="utf-8")

    assert cli._stored_refresh_token({"command": "receipt", "account": "bob", "country": "AT"}) == "bob-token"


def test_login_uses_selected_accounts_country_token(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})
    api = cli.lidl_plus_login(
        {
            "command": "receipt",
            "selected_account": "bob",
            "country": "AT",
            "language": "de",
        }
    )

    assert api.refresh_token == "rotated-refresh-token"
    assert capsys.readouterr().out == "Using account: bob\n"


def test_adding_account_sets_default_even_if_unregistered_token_file_exists(isolated_account_storage):
    isolated_account_storage.mkdir(parents=True)
    cli.DEFAULT_TOKEN_FILE.write_text("unregistered-token\n", encoding="utf-8")

    cli._save_account_refresh_token(FakeApi(), {"account": "second"})

    config = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))
    assert config["default"] == "second"
    assert "default" not in config["accounts"]
    assert cli.DEFAULT_TOKEN_FILE.read_text(encoding="utf-8") == "unregistered-token\n"


def test_auth_creates_account_from_pasted_token_and_sets_default(capsys, isolated_account_storage):
    cli.authenticate(
        {
            "command": "auth",
            "account": "new",
            "name": "personal",
            "country": "AT",
            "language": "de",
            "token": "pasted-token",
            "show_refresh_token": False,
        }
    )

    config = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))
    token_file = cli._account_token_file({}, "AT", "personal")
    assert config["default"] == "personal"
    assert config["accounts"]["personal"]["tokens"]["AT"] == str(token_file)
    assert config["accounts"]["personal"]["language"] == "de"
    assert config["accounts"]["personal"]["country"] == "AT"
    assert token_file.read_text(encoding="utf-8") == "pasted-token\n"
    assert token_file.stat().st_mode & 0o777 == 0o600
    output = capsys.readouterr().out
    assert output == (
        "Created account 'personal' (language: de, country: AT). "
        "It is now the default account.\n"
    )
    assert "pasted-token" not in output


def test_auth_creating_account_uses_new_account_as_default(isolated_account_storage, capsys):
    isolated_account_storage.mkdir(parents=True)
    cli.DEFAULT_TOKEN_FILE.write_text("unregistered-token\n", encoding="utf-8")

    cli.authenticate(
        {
            "command": "auth",
            "account": "new",
            "name": "second",
            "country": "AT",
            "language": "de",
            "token": "new-token",
        }
    )

    assert cli._load_accounts().default == "second"
    assert "default" not in cli._load_accounts().accounts
    assert cli.DEFAULT_TOKEN_FILE.read_text(encoding="utf-8") == "unregistered-token\n"
    assert capsys.readouterr().out == (
        "Created account 'second' (language: de, country: AT). It is now the default account.\n"
    )


def test_guest_receipt_flow_accepts_token_without_persisting(isolated_account_storage, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_auth_mode", lambda args: "paste token")
    api = cli.lidl_plus_login(
        {
            "command": "receipt",
            "selected_account": "guest",
            "country": "AT",
            "language": "de",
            "token": "temporary-token",
        }
    )
    cli._save_account_refresh_token(api, {"selected_account": "guest"})

    assert api.refresh_token == "temporary-token"
    assert not (isolated_account_storage / "accounts.json").exists()
    assert capsys.readouterr().out == "Using account: guest\n"


def test_guest_receipt_flow_supports_browser_login(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_auth_mode", lambda args: "browser login")
    monkeypatch.setattr(cli, "_browser_login", lambda args, language, country: FakeApi())

    api = cli.lidl_plus_login(
        {
            "command": "coupon",
            "selected_account": "guest",
            "country": "AT",
            "language": "de",
        }
    )

    assert api is not None
    assert capsys.readouterr().out == "Using account: guest\n"


def test_auth_updates_token_and_renames_existing_account(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "old-name"})

    cli.authenticate(
        {
            "command": "auth",
            "account": "old-name",
            "name": "new-name",
            "country": "AT",
            "language": "de",
            "token": "replacement-token",
        }
    )

    config = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))
    assert "old-name" not in config["accounts"]
    assert config["default"] == "new-name"
    token_file = Path(config["accounts"]["new-name"]["tokens"]["AT"])
    assert token_file.read_text(encoding="utf-8") == "replacement-token\n"
    output = capsys.readouterr().out
    assert output.splitlines() == [
        "Renamed account 'old-name' to 'new-name'.",
        "Updated token for account 'new-name'.",
        "Account 'new-name': Set language to 'de'.",
    ]
    assert "replacement-token" not in output


def test_auth_can_delete_selected_account_without_loading_token(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "remove-me"})
    token_file = cli._account_token_file({}, "AT", "remove-me")

    cli.authenticate({"command": "auth", "account": "remove-me", "delete": True, "yes": True})

    assert not token_file.exists()
    assert "remove-me" not in cli._load_accounts().accounts
    assert capsys.readouterr().out == "Deleted account 'remove-me'.\n"


def test_auth_existing_account_can_be_renamed_without_reauthenticating(monkeypatch, isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "old-name"})
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    actions = iter(["update name", "exit"])
    messages = []
    prompts = []
    monkeypatch.setattr(
        cli,
        "_select_option",
        lambda prompt, choices, default=None, message=None: (
            messages.append(message) or next(actions)
        ),
    )

    def input_value(prompt):
        prompts.append(prompt)
        return "new-name"

    monkeypatch.setattr("builtins.input", input_value)

    cli.authenticate({"command": "auth", "account": "old-name"})

    config = cli._load_accounts()
    assert "old-name" not in config.accounts
    assert "new-name" in config.accounts
    assert config.default == "new-name"
    assert capsys.readouterr().out == ""
    assert messages == [None, "Renamed account 'old-name' to 'new-name'."]
    assert prompts == ["New account name (current: old-name; Enter to skip): "]


def test_auth_account_menu_returns_after_token_update_until_exit(monkeypatch, isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "personal"})
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    actions = iter(["update token", "exit"])
    menu_calls = []
    messages = []

    def select(prompt, choices, default=None, message=None):
        menu_calls.append(choices)
        messages.append(message)
        return next(actions)

    monkeypatch.setattr(cli, "_select_option", select)
    monkeypatch.setattr(cli, "_auth_mode", lambda args: "paste token")
    monkeypatch.setattr(cli, "_token_input", lambda args, prompt: "new-token")

    cli.authenticate(
        {
            "command": "auth",
            "account": "personal",
            "country": "AT",
            "language": "de",
        }
    )

    assert menu_calls == [
        ["update name", "update token", "delete account", "exit"],
        ["update name", "update token", "delete account", "exit"],
    ]
    assert (
        cli._stored_refresh_token({"command": "receipt", "selected_account": "personal", "country": "AT"})
        == "new-token"
    )
    assert capsys.readouterr().out == ""
    assert messages == [
        None,
        "Updated token for account 'personal'.\nAccount 'personal': Set language to 'de'.",
    ]
    assert "new-token" not in "\n".join(message or "" for message in messages)


def test_update_token_uses_saved_profile_settings(monkeypatch, isolated_account_storage):
    cli._create_account("personal", "de", "AT")
    monkeypatch.setattr(cli, "_auth_mode", lambda args: "paste token")
    monkeypatch.setattr(cli, "_token_input", lambda args, prompt: "replacement-token")
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))

    token = cli._update_account_from_prompt("personal", "token", {}, announce=False)

    assert token == "replacement-token"
    profile = cli._load_accounts().accounts["personal"]
    assert profile.language == "de"
    assert profile.country == "AT"


def test_account_command_without_action_starts_with_account_selection(monkeypatch, capsys, isolated_account_storage):
    cli._create_account("personal", "de", "AT")
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    actions = iter(["personal (default)", "back", None])
    menu_calls = []

    def select(prompt, choices, default=None):
        menu_calls.append(choices)
        return next(actions)

    monkeypatch.setattr(cli, "_select_option", select)

    with pytest.raises(cli._GoBack):
        cli.manage_accounts({"account_command": None})

    assert len(menu_calls) == 3
    assert menu_calls[0] == ["new account", "personal (default)"]
    assert menu_calls[1] == [
        "update name",
        "update token",
        "set default",
        "update language",
        "update country",
        "delete account",
        "back",
    ]
    assert menu_calls[2] == menu_calls[0]
    assert capsys.readouterr().out == ""


def test_account_management_creates_and_updates_account_settings(isolated_account_storage, capsys):
    cli.manage_accounts(
        {
            "account_command": "create",
            "name": "personal",
            "language": "DE",
            "country": "at",
        }
    )
    cli.manage_accounts(
        {
            "account_command": "set-language",
            "name": "personal",
            "language": "fr",
        }
    )
    cli.manage_accounts(
        {
            "account_command": "set-country",
            "name": "personal",
            "country": "pl",
        }
    )

    profile = cli._load_accounts().accounts["personal"]
    assert profile.language == "fr"
    assert profile.country == "PL"
    assert capsys.readouterr().out.splitlines() == [
        "Created account 'personal' (language: de, country: AT). It is now the default account.",
        "Account 'personal': Changed language from 'de' to 'fr'.",
        "Account 'personal': Changed country from 'AT' to 'PL'.",
    ]


def test_blank_account_values_skip_changes(isolated_account_storage, capsys):
    cli._create_account("personal", "de", "AT")

    cli.manage_accounts(
        {"account_command": "rename", "name": "personal", "new_name": ""}
    )
    cli.manage_accounts(
        {"account_command": "set-language", "name": "personal", "language": ""}
    )
    cli.manage_accounts(
        {"account_command": "set-country", "name": "personal", "country": ""}
    )

    profile = cli._load_accounts().accounts["personal"]
    assert profile.tokens == {}
    assert profile.language == "de"
    assert profile.country == "AT"
    assert capsys.readouterr().out.splitlines() == [
        "Account name unchanged ('personal'); rename skipped.",
        "Account 'personal': language unchanged ('de'); update skipped.",
        "Account 'personal': country unchanged ('AT'); update skipped.",
    ]


def test_new_account_can_skip_language_and_country(isolated_account_storage, capsys):
    cli.manage_accounts({"account_command": "create", "name": "personal"})

    profile = cli._load_accounts().accounts["personal"]
    assert profile.tokens == {}
    assert profile.language is None
    assert profile.country is None
    assert capsys.readouterr().out == (
        "Created account 'personal' (language: not set (skipped), "
        "country: not set (skipped)). It is now the default account.\n"
    )


def test_blank_token_skips_update_without_changing_saved_token(
    monkeypatch, isolated_account_storage
):
    cli._create_account("personal", "de", "AT")
    token_file = cli._account_token_file({}, "AT", "personal")
    token_file.parent.mkdir(parents=True)
    token_file.write_text("existing-token\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_auth_mode", lambda args: "paste token")
    monkeypatch.setattr(cli, "_token_input", lambda args, prompt: None)

    result = cli._update_account_from_prompt("personal", "token", {}, announce=False)

    assert result is cli._SKIP_INPUT
    assert token_file.read_text(encoding="utf-8") == "existing-token\n"


def test_account_management_actions_run_from_cli_without_prompts(
    monkeypatch, isolated_account_storage
):
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    commands = [
        ["account", "create", "personal", "--language", "de", "--country", "AT"],
        ["account", "set-language", "personal", "fr"],
        ["account", "set-country", "personal", "PL"],
        ["account", "set-token", "personal", "--country", "PL", "--token", "saved-token"],
        ["account", "set-default", "personal"],
        ["account", "list"],
        ["account", "rename", "personal", "household"],
        ["account", "delete", "household", "--yes"],
    ]

    for command in commands:
        monkeypatch.setattr(cli.sys, "argv", ["lidl-plus", *command])
        cli.main()

    assert cli._load_accounts().accounts == {}


def test_saved_account_language_and_country_are_used_for_login(
    monkeypatch, isolated_account_storage
):
    cli.manage_accounts(
        {
            "account_command": "create",
            "name": "personal",
            "language": "de",
            "country": "AT",
        }
    )
    browser_login = {}
    monkeypatch.setattr(
        cli,
        "_browser_login",
        lambda args, language, country: browser_login.update(
            {"language": language, "country": country}
        )
        or FakeApi(),
    )
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    args = {"command": "receipt", "selected_account": "personal"}

    cli.lidl_plus_login(args)

    assert browser_login == {"language": "de", "country": "AT"}
    assert args["language"] == "de"
    assert args["country"] == "AT"


def test_account_management_selects_account_before_showing_actions(
    monkeypatch, isolated_account_storage
):
    cli.manage_accounts(
        {
            "account_command": "create",
            "name": "personal",
            "language": "de",
            "country": "AT",
        }
    )
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    selections = iter(["personal (default)", "update language", "update country", "back", None])
    shown_choices = []
    shown_messages = []

    def select(prompt, choices, default=None, message=None):
        shown_choices.append(choices)
        shown_messages.append(message)
        return next(selections)

    inputs = iter(["fr", "PL"])
    prompts = []
    monkeypatch.setattr(cli, "_select_option", select)

    def input_value(prompt):
        prompts.append(prompt)
        return next(inputs)

    monkeypatch.setattr("builtins.input", input_value)

    with pytest.raises(cli._GoBack):
        cli._account_management_menu()

    assert shown_choices[0] == ["new account", "personal (default)"]
    assert shown_choices[1] == [
        "update name",
        "update token",
        "set default",
        "update language",
        "update country",
        "delete account",
        "back",
    ]
    assert shown_messages == [
        None,
        None,
        "Account 'personal': Changed language from 'de' to 'fr'.",
        "Account 'personal': Changed country from 'AT' to 'PL'.",
        None,
    ]
    assert prompts == [
        "New language (current: de; de, en, ...; Enter to skip): ",
        "New country (current: AT; DE, AT, PL, ...; Enter to skip): ",
    ]
    profile = cli._load_accounts().accounts["personal"]
    assert profile.language == "fr"
    assert profile.country == "PL"


def test_blank_account_setting_skips_change_and_returns_to_menu(
    monkeypatch, capsys, isolated_account_storage
):
    cli._create_account("personal", "de", "AT")
    monkeypatch.setattr(cli.sys, "stdin", type("Terminal", (), {"isatty": lambda self: True})())
    selections = iter(["personal (default)", "update country", "back", None])
    shown_messages = []
    inputs = iter([""])

    def select(prompt, choices, default=None, message=None):
        shown_messages.append(message)
        return next(selections)

    monkeypatch.setattr(cli, "_select_option", select)
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))

    with pytest.raises(cli._GoBack):
        cli._account_management_menu()

    assert cli._load_accounts().accounts["personal"].country == "AT"
    assert capsys.readouterr().out == ""
    assert shown_messages == [
        None,
        None,
        "Account 'personal': country unchanged ('AT'); update skipped.",
        None,
    ]


def test_account_delete_requires_explicit_noninteractive_confirmation(isolated_account_storage):
    cli._save_account_refresh_token(FakeApi(), {"account": "personal"})

    with pytest.raises(ValueError, match="requires confirmation"):
        cli.manage_accounts({"account_command": "delete", "name": "personal"})

    assert "personal" in cli._load_accounts().accounts


def test_auth_prints_refresh_token_only_when_requested(isolated_account_storage, capsys):
    cli.authenticate(
        {
            "command": "auth",
            "account": "new",
            "name": "personal",
            "country": "AT",
            "language": "de",
            "token": "pasted-token",
            "show_refresh_token": True,
        }
    )

    assert capsys.readouterr().out == (
        "Created account 'personal' (language: de, country: AT). "
        "It is now the default account.\npasted-token\n"
    )


def test_set_default_account_updates_registry(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob"})

    cli.manage_accounts({"account_command": "set-default", "name": "bob"})

    config = json.loads((isolated_account_storage / "accounts.json").read_text(encoding="utf-8"))
    assert config["default"] == "bob"
    assert capsys.readouterr().out == "Changed default account from 'alice' to 'bob'.\n"


def test_set_default_notifies_when_only_one_account_exists(
    isolated_account_storage, capsys
):
    cli._save_account_refresh_token(FakeApi(), {"account": "alice"})

    cli.manage_accounts({"account_command": "set-default", "name": "alice"})

    assert cli._load_accounts().default == "alice"
    assert capsys.readouterr().out == (
        "Default account cannot be changed because there is only one account.\n"
    )


def test_set_default_rejects_unknown_account(isolated_account_storage):
    with pytest.raises(ValueError, match="not registered"):
        cli.manage_accounts({"account_command": "set-default", "name": "unknown"})


def test_account_cli_can_rename_delete_and_set_token(isolated_account_storage, capsys):
    cli._save_account_refresh_token(FakeApi(), {"account": "old-name"})
    cli.manage_accounts({"account_command": "rename", "name": "old-name", "new_name": "new-name"})
    cli.manage_accounts(
        {
            "account_command": "set-token",
            "name": "new-name",
            "country": "PL",
            "token": "polish-token",
        }
    )

    config = cli._load_accounts()
    token_file = Path(config.accounts["new-name"].tokens["PL"])
    assert config.default == "new-name"
    assert token_file.read_text(encoding="utf-8") == "polish-token\n"
    cli.manage_accounts({"account_command": "delete", "name": "new-name", "yes": True})
    assert not token_file.exists()
    assert cli._load_accounts().accounts == {}
    assert capsys.readouterr().out.splitlines() == [
        "Renamed account 'old-name' to 'new-name'.",
        "Updated PL token for account 'new-name'.",
        "Account 'new-name': Changed country from 'AT' to 'PL'.",
        "Deleted account 'new-name'.",
    ]


def test_deleting_account_keeps_token_file_referenced_by_another_account(isolated_account_storage):
    shared_token = isolated_account_storage / "shared-token"
    cli._save_account_refresh_token(FakeApi(), {"account": "alice", "token_file": shared_token})
    cli._save_account_refresh_token(FakeApi(), {"account": "bob", "token_file": shared_token})

    cli.manage_accounts({"account_command": "delete", "name": "alice", "yes": True})

    assert shared_token.read_text(encoding="utf-8") == "rotated-refresh-token\n"
    assert "bob" in cli._load_accounts().accounts


def test_save_tickets_writes_individual_json_and_skips_existing_receipts(
    monkeypatch, tmp_path, capsys, isolated_account_storage
):
    class ReceiptApi(FakeApi):
        def __init__(self):
            self.requested_ticket_ids = []

        def tickets(self):
            return [{"id": "existing"}, {"id": "new"}]

        def ticket(self, ticket_id):
            self.requested_ticket_ids.append(ticket_id)
            return {
                "ticket": {
                    "id": ticket_id,
                    "htmlPrintedReceipt": f"<p>{ticket_id}</p>",
                },
            }

    api = ReceiptApi()
    output_dir = tmp_path / "receipts"
    output_dir.mkdir()
    (output_dir / "existing.json").write_text(
        '{"ticket": {"htmlPrintedReceipt": "<p>existing</p>"}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: api)

    cli.save_tickets(
        {
            "limit": 10,
            "all": True,
            "output_dir": output_dir,
            "token_file": tmp_path / "refresh_token",
            "account": "default",
        }
    )

    assert api.requested_ticket_ids == ["new"]
    assert json.loads((output_dir / "new.json").read_text(encoding="utf-8")) == {
        "ticket": {"id": "new", "htmlPrintedReceipt": "<p>new</p>"}
    }
    assert (output_dir / "new.html").read_text(encoding="utf-8") == "<p>new</p>"
    history = json.loads((output_dir / "run-history.json").read_text(encoding="utf-8"))
    assert len(history) == 1
    assert history[0]["total_receipts"] == 2
    assert history[0]["receipt_ids"] == ["existing", "new"]
    assert history[0]["fetched_receipt_ids"] == ["new"]
    assert datetime.fromisoformat(history[0]["created_at"]).tzinfo is not None
    assert capsys.readouterr().out == f"Saved 1 receipt(s) of 2 selected to {output_dir}\n"


def test_save_tickets_refetches_existing_receipt_without_html(
    monkeypatch, tmp_path, isolated_account_storage
):
    class ReceiptApi(FakeApi):
        def __init__(self):
            self.requested_ticket_ids = []

        def tickets(self):
            return [{"id": "receipt"}]

        def ticket(self, ticket_id):
            self.requested_ticket_ids.append(ticket_id)
            return {"ticket": {"id": ticket_id, "htmlPrintedReceipt": "<p>receipt</p>"}}

    api = ReceiptApi()
    output_dir = tmp_path / "receipts"
    output_dir.mkdir()
    (output_dir / "receipt.json").write_text(
        '{"ticket": {"id": "receipt", "htmlPrintedReceipt": null}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: api)

    cli.save_tickets(
        {
            "limit": 1,
            "all": False,
            "output_dir": output_dir,
            "token_file": tmp_path / "refresh_token",
            "account": "default",
        }
    )

    assert api.requested_ticket_ids == ["receipt"]
    assert json.loads((output_dir / "receipt.json").read_text(encoding="utf-8")) == {
        "ticket": {"id": "receipt", "htmlPrintedReceipt": "<p>receipt</p>"}
    }


def test_save_tickets_appends_to_run_history(monkeypatch, tmp_path, isolated_account_storage):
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
            "account": "default",
        }
    )

    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(history) == 2
    assert history[0] == {"total_receipts": 1}
    assert history[1]["receipt_ids"] == ["receipt"]


def test_save_ticket_by_id_skips_receipt_listing(monkeypatch, tmp_path, isolated_account_storage):
    class ReceiptApi(FakeApi):
        def __init__(self):
            self.requested_ticket_ids = []

        def tickets(self):
            pytest.fail("tickets() should not be called when a receipt ID is provided")

        def ticket(self, ticket_id):
            self.requested_ticket_ids.append(ticket_id)
            return {"id": ticket_id, "htmlPrintedReceipt": "<p>selected</p>"}

    api = ReceiptApi()
    output_dir = tmp_path / "receipts"
    monkeypatch.setattr(cli, "lidl_plus_login", lambda args: api)

    cli.save_tickets(
        {
            "receipt_id": "receipt-123",
            "limit": 1,
            "all": False,
            "output_dir": output_dir,
            "token_file": tmp_path / "refresh_token",
            "account": "default",
        }
    )

    assert api.requested_ticket_ids == ["receipt-123"]
    assert json.loads((output_dir / "receipt-123.json").read_text(encoding="utf-8")) == {
        "id": "receipt-123",
        "htmlPrintedReceipt": "<p>selected</p>",
    }
    assert (output_dir / "receipt-123.html").read_text(encoding="utf-8") == "<p>selected</p>"
    history = json.loads((output_dir / "run-history.json").read_text(encoding="utf-8"))
    assert history[0]["receipt_ids"] == ["receipt-123"]
    assert history[0]["fetched_receipt_ids"] == ["receipt-123"]
