#!/usr/bin/env python3
"""Lidl Plus command-line tool."""

import os
import sys
from collections.abc import Callable
from dataclasses import replace
from getpass import getpass
from pathlib import Path

import requests

from lidlplus import LidlPlusApi
from lidlplus.exceptions import LegalTermsException, LoginError, WebBrowserException
from lidlplus.cli.cli_accounts import AccountConfig, AccountProfile, AccountStore
from lidlplus.cli.cli_commands import (
    activate_coupons as run_activate_coupons,
    available_coupon,
    parse_api_datetime,
    save_tickets as run_save_tickets,
)
from lidlplus.cli.cli_parser import COMMANDS, get_arguments as parse_arguments
from lidlplus.cli.cli_prompts import select_option

DEFAULT_TOKEN_FILE = Path.home() / ".config" / "lidl-plus" / "refresh_token"
TOKEN_DIRECTORY = Path.home() / ".config" / "lidl-plus"


class _GoBack(Exception):
    """Return from the current interactive flow to the command menu."""


_SKIP_INPUT = object()


def _retry_value_error(action, *, interactive, reset=None):
    """Retry a user action after validation errors, or re-raise in batch mode."""
    while interactive:
        try:
            return action()
        except ValueError as error:
            print(error)
            if reset is not None:
                reset()
    return action()


def _rename_account_from_prompt(account_name):
    new_name = input(f"New account name (current: {account_name}; Enter to skip): ").strip()
    if not new_name:
        return account_name, f"Account name unchanged ({account_name!r}); rename skipped."
    _rename_account(account_name, new_name)
    return new_name, f"Renamed account {account_name!r} to {new_name!r}."


_ACCOUNT_SETTING_HINTS = {
    "language": ("language", "de, en, ..."),
    "country": ("country", "DE, AT, PL, ..."),
}


def _prompt_account_setting(setting, *, current=None, skip_context=None):
    try:
        label, examples = _ACCOUNT_SETTING_HINTS[setting]
    except KeyError as error:
        raise ValueError(f"Unsupported account setting: {setting}") from error
    if current is None:
        return input(
            f"Enter your {label} ({examples}; Enter to skip {skip_context}): "
        ).strip()
    return input(f"New {label} (current: {current}; {examples}; Enter to skip): ").strip()


def _clear_auth_options(args):
    for key in ("token", "country", "language"):
        args.pop(key, None)


def _create_account_from_prompt():
    name = input("New account name (Enter to cancel): ").strip()
    if not name:
        return None, "Account creation skipped; no account name was provided."
    language = input("Enter your language (de, en, ...; Enter to skip): ").strip()
    country = input("Enter your country (DE, AT, PL, ...; Enter to skip): ").strip()
    _create_account(name, language, country)
    return name, _announce_account_created(name)


def _prompt_new_account_name(args, config) -> tuple[str | None, str | None, bool]:
    name = ""
    while not name:
        candidate = args.get("name")
        if candidate is None:
            candidate = input("New account name (Enter to cancel): ")
        if not isinstance(candidate, str):
            raise ValueError("Account name must be a string")
        name = candidate.strip()
        if not name:
            notice = "Account creation skipped; no account name was provided."
            if args.get("account") is None and sys.stdin.isatty():
                return None, notice, True
            print(notice)
            return None, None, False
        if name in {"guest", "new", "default", "new account"} or name in config.accounts:
            error = ValueError(f"Account name {name!r} is empty, reserved, or already exists")
            if not sys.stdin.isatty():
                raise error
            print(error)
            args.pop("name", None)
            name = ""
            continue
    return name, None, False


def _get_password(prompt):
    if sys.version_info >= (3, 14):
        return getpass(prompt, echo_char="*")
    return getpass(prompt)


def _select_option(
    prompt: str,
    choices: list[str],
    default: str | None = None,
    display_choices: list[str] | None = None,
    message: str | None = None,
) -> str | None:
    selected = select_option(prompt, choices, default, display_choices, message)
    if selected is not None and not isinstance(selected, str):
        raise TypeError("Account menu selection must be a string")
    return selected


def _select_command():
    """Prompt for a command when the CLI is started without arguments."""
    commands = list(COMMANDS)
    command = _select_option(
        "Choose a command:",
        commands,
        display_choices=[f"{name} - {description}" for name, description in COMMANDS.items()],
    )
    if command is None:
        raise SystemExit(0)
    return command


def get_arguments(argv=None):
    """Return parsed command-line arguments."""
    return parse_arguments(argv, select_command=_select_command)


def _account_store():
    return AccountStore(TOKEN_DIRECTORY, DEFAULT_TOKEN_FILE, LidlPlusApi)


def _country_token_file(args, country):
    return _account_store().country_token_file(country, args.get("token_file"))


def _account_config_path():
    return _account_store().config_path()


def _existing_account_names(config: AccountConfig | None = None) -> list[str]:
    return _account_store().existing_names(config)


def _account_selection_labels(names, default):
    return {name: f"{name} (default)" if name == default else name for name in names}


def _load_accounts() -> AccountConfig:
    return _account_store().load()


def _save_accounts(config: AccountConfig) -> None:
    _account_store().save(config)


def _create_account(name, language="", country=""):
    _account_store().create(name, language, country)


def _set_account_setting(name, setting, value):
    _account_store().set_setting(name, setting, value)


def _setting_change_message(setting, previous, current):
    if previous == current:
        return None
    if previous is None:
        return f"Set {setting} to {current!r}."
    return f"Changed {setting} from {previous!r} to {current!r}."


def _skipped_setting_message(name, setting, current):
    if current:
        return f"Account {name!r}: {setting} unchanged ({current!r}); update skipped."
    return f"Account {name!r}: {setting} remains unset; update skipped."


def _combine_notices(*notices):
    return "\n".join(notice for notice in notices if notice)


def _account_default_label(config):
    return config.default or "none"


def _announce_account_created(name):
    config = _load_accounts()
    profile = config.accounts[name]
    default_note = " It is now the default account." if config.default == name else ""
    language = profile.language or "not set (skipped)"
    country = profile.country or "not set (skipped)"
    return f"Created account {name!r} (language: {language}, country: {country}).{default_note}"


def _select_account(args, notice=None):
    config = _load_accounts()
    requested = args.get("account")
    is_auth = args.get("command") == "auth"

    if requested is None and sys.stdin.isatty():
        names = _existing_account_names(config)
        labels = _account_selection_labels(names, config.default)
        if is_auth:
            options = ["new", *labels.values()]
        else:
            options = ["guest"]
            options.extend(labels.values())
        default = labels.get(config.default, options[0]) if config.default is not None else options[0]
        if notice is None:
            selected = _select_option("Choose an account:", options, default=default)
        else:
            selected = _select_option("Choose an account:", options, default=default, message=notice)
        if selected is None:
            raise _GoBack
        requested = next((name for name, label in labels.items() if label == selected), selected)
    elif requested is None:
        requested = "new" if is_auth else (config.default or "guest")

    if not isinstance(requested, str):
        raise ValueError("Account name must be a string")
    requested = requested.strip()
    if not requested:
        raise ValueError("Account name must not be empty")
    if requested == "new" and not is_auth:
        raise ValueError("The 'new' selection is only available for authentication")
    if requested not in {"guest", "new"} and requested not in _existing_account_names(config):
        raise ValueError(f"Account {requested!r} is not registered; authenticate it first")
    if is_auth and requested == "guest":
        raise ValueError("Authentication requires a saved account or the 'new' option")
    return requested


def _account_token_file(args, country, account_name):
    return _account_store().account_token_file(
        country,
        account_name,
        args.get("token_file"),
    )


def _save_account_refresh_token(api, args, account_name=None):
    account_name = account_name or args.get("selected_account") or args.get("account") or _account_name(args)
    if account_name == "guest":
        return
    if not api.credential_token:
        return
    config = _load_accounts()
    token_file = _account_token_file(args, api.country, account_name)
    _save_refresh_token(api, token_file)

    profile = config.accounts.setdefault(account_name, AccountProfile())
    profile.tokens[api.country.upper()] = str(token_file.resolve())
    profile.country = profile.country or api.country.upper()
    if args.get("language"):
        profile.language = profile.language or args["language"].lower()
    if config.default is None:
        config.default = account_name
    _save_accounts(config)


def _save_token_value(token, country, account_name, args, language=None):
    _account_store().save_token_value(
        token,
        country,
        account_name,
        args.get("token_file"),
        language,
    )


def _delete_account(name):
    _account_store().delete(name)


def _rename_account(name, new_name):
    _account_store().rename(name, new_name)


def _confirm_account_deletion(name, confirmed=False):
    if confirmed:
        return True
    if not sys.stdin.isatty():
        raise ValueError("Account deletion requires confirmation; pass --yes")
    answer = _select_option(f"Delete account {name}?", ["no", "yes"])
    return answer == "yes"


def _select_saved_account(prompt="Choose an account:"):
    names = _existing_account_names()
    config = _load_accounts()
    labels = _account_selection_labels(names, config.default)
    if not labels:
        return None
    default = labels.get(config.default, next(iter(labels.values()))) if config.default is not None else next(
        iter(labels.values())
    )
    selected = _select_option(prompt, list(labels.values()), default=default)
    if selected is None:
        return None
    return next(name for name, label in labels.items() if label == selected)


def _stored_refresh_token(args, country=None):
    account_name = args.get("selected_account") or _account_name(args)
    token_file = _account_token_file(args, country or args.get("country") or "", account_name)
    if args["command"] != "auth" and token_file.is_file():
        return token_file.read_text(encoding="utf-8").strip()
    return ""


def _save_refresh_token(api, token_file):
    token = api.credential_token
    if not token:
        return
    path = token_file.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as token_stream:
        token_stream.write(f"{token}\n")
    path.chmod(0o600)


def lidl_plus_login(args):
    """Return an authenticated client for the selected or temporary account."""
    account_name = args.get("selected_account") or _select_account(args)
    args["selected_account"] = account_name
    print(f"Using account: {account_name}")
    config = _load_accounts()
    profile = config.accounts.get(account_name, AccountProfile())
    language = args.get("language") or profile.language
    country = args.get("country") or profile.country
    if not language:
        language = input("Enter your language (de, en, ...; Enter to skip login): ")
        if not language.strip():
            print("Login skipped; language was not changed.")
            raise _GoBack
    if not country:
        country = input("Enter your country (DE, AT, PL, ...; Enter to skip login): ")
        if not country.strip():
            print("Login skipped; country was not changed.")
            raise _GoBack
    language = language.strip().lower()
    country = country.strip().upper()
    args["language"] = language
    args["country"] = country
    if account_name in config.accounts:
        profile = config.accounts[account_name]
        changed = False
        if not profile.language:
            profile.language = language
            changed = True
        if not profile.country:
            profile.country = country
            changed = True
        if changed:
            _save_accounts(config)
    if account_name == "guest":
        mode = _auth_mode(args)
        if mode is None:
            raise _GoBack
        if mode == "paste token":
            token = _token_input(
                args,
                "Paste the authentication token for this run (Enter to skip): ",
            )
            if token is None:
                print("Guest token update skipped; no token was changed.")
                raise _GoBack
            return LidlPlusApi(language, country, token)
        return _browser_login(args, language, country)

    saved_token = _stored_refresh_token(args, country)
    if saved_token:
        return LidlPlusApi(language, country, saved_token)

    return _browser_login(args, language, country)


def _browser_login(args, language, country):
    """Authenticate with browser-based email or phone login."""
    login_method = input("Login with email or phone number? ([e]mail / [p]hone): ").lower()
    if login_method not in {"e", "p"}:
        raise LoginError('Login method must be "e" or "p"')

    prompt = "Enter your Lidl Plus email: " if login_method == "e" else "Enter your Lidl Plus phone number: "
    username = args.get("user") or input(prompt)
    password = args.get("password") or _get_password("Enter your Lidl Plus password: ")
    api = LidlPlusApi(language, country)
    verification_prompt = f"Enter the verification code you received via {args.get('2fa', 'phone')}: "
    api.login(
        username,
        password,
        login_method,
        verify_token_func=lambda: input(verification_prompt),
        verify_mode=args.get("2fa", "phone"),
        headless=args.get("headless", False),
        accept_legal_terms=not args.get("not_accept_legal_terms", False),
    )
    return api


def _token_input(args, prompt):
    token = (args.get("token") or _get_password(prompt)).strip()
    if not token:
        return None
    return token


def _auth_mode(args):
    if args.get("token"):
        return "paste token"
    if not sys.stdin.isatty():
        return "browser login"
    return _select_option("How would you like to provide a token?", ["browser login", "paste token"])


def _account_token_update_notice(account_name, old_profile):
    profile = _load_accounts().accounts.get(account_name, AccountProfile())
    messages = [f"Updated token for account {account_name!r}."]
    for setting in ("language", "country"):
        change = _setting_change_message(setting, getattr(old_profile, setting), getattr(profile, setting))
        if change:
            messages.append(f"Account {account_name!r}: {change}")
    return "\n".join(messages)


def _update_account_from_prompt(account_name, field, args=None, announce=True):
    profile = _load_accounts().accounts.get(account_name, AccountProfile())
    if field in _ACCOUNT_SETTING_HINTS:
        value = _prompt_account_setting(field, current=getattr(profile, field) or "not set")
        return manage_accounts(
            {"account_command": f"set-{field}", "name": account_name, field: value},
            emit=False,
        )
    if field != "token":
        raise ValueError(f"Unsupported account update: {field}")

    args = args or {}
    old_profile = replace(profile)
    language = args.get("language") or profile.language
    country = args.get("country") or profile.country
    if not language:
        language = _prompt_account_setting("language", skip_context="token update")
        if not language:
            return _SKIP_INPUT
    if not country:
        country = _prompt_account_setting("country", skip_context="token update")
        if not country:
            return _SKIP_INPUT
    language = language.strip().lower()
    country = country.strip().upper()
    mode = _auth_mode(args)
    if mode is None:
        return None
    if mode == "paste token":
        token = _token_input(args, "Paste the authentication token (Enter to skip): ")
        if token is None:
            return _SKIP_INPUT
        api = LidlPlusApi(language, country, token)
    else:
        api = _browser_login(args, language, country)
    _save_token_value(api.credential_token, api.country, account_name, args, language)
    if announce:
        print(_account_token_update_notice(account_name, old_profile))
    return api.credential_token


def _auth_account_actions(account_name, args, notice=None):
    action = "continue"
    while action not in {None, "exit"}:
        prompt = f"Manage account {account_name}:"
        choices = ["update name", "update token", "delete account", "exit"]
        if notice is None:
            action = _select_option(prompt, choices)
        else:
            action = _select_option(prompt, choices, message=notice)
        notice = None
        if action is None:
            return None
        if action == "exit":
            return "exit"
        if action == "update name":
            account_name, notice = _retry_value_error(
                lambda: _rename_account_from_prompt(account_name),
                interactive=True,
            )
        elif action == "update token":
            old_profile = _load_accounts().accounts.get(account_name, AccountProfile())
            token = _retry_value_error(
                lambda: _update_account_from_prompt(account_name, "token", args, announce=False),
                interactive=True,
            )
            if token is not None:
                if token is _SKIP_INPUT:
                    notice = f"Token update skipped for account {account_name!r}; saved token unchanged."
                else:
                    notice = _account_token_update_notice(account_name, old_profile)
        elif _confirm_account_deletion(account_name):
            _delete_account(account_name)
            print(f"Deleted account {account_name!r}.")
            return "exit"
        else:
            notice = "Account deletion cancelled."


def _account_name(args):
    return args.get("selected_account") or _select_account(args)


def authenticate(args):
    """Create or manage a saved account."""
    account_notice = None
    should_select_account = True
    while should_select_account:
        should_select_account, account_notice = _authenticate_account(args, account_notice)


def _authenticate_account(args, account_notice):
    config = _load_accounts()
    account_name = _select_account(args, notice=account_notice)
    if account_name == "new":
        account_name, account_notice, should_return_to_menu = _prompt_new_account_name(args, config)
        if should_return_to_menu:
            return True, account_notice
        if account_name is None:
            return False, None

        token = _retry_value_error(
            lambda: _update_account_from_prompt(account_name, "token", args, announce=False),
            interactive=sys.stdin.isatty(),
            reset=lambda: _clear_auth_options(args),
        )
        if token is _SKIP_INPUT:
            notice = "Account creation skipped; no account or token was saved."
            if args.get("account") is None and sys.stdin.isatty():
                return True, notice
            print(notice)
            return False, None
        if token is None:
            return args.get("account") is None, None
        args.pop("token", None)
        notice = _announce_account_created(account_name)
        if args.get("show_refresh_token"):
            print(notice)
            print(token)
        elif sys.stdin.isatty():
            if _auth_account_actions(account_name, args, notice=notice) is None:
                return args.get("account") is None, None
        else:
            print(notice)
        return False, None

    if args.get("delete"):
        if _confirm_account_deletion(account_name, args.get("yes", False)):
            _delete_account(account_name)
            print(f"Deleted account {account_name!r}.")
            return False, None
        if sys.stdin.isatty():
            if (
                _auth_account_actions(account_name, args, notice="Account deletion cancelled.") is None
                and args.get("account") is None
            ):
                return True, None
        else:
            print("Account deletion cancelled.")
        return False, None

    notice = None
    if args.get("name"):
        new_name = args["name"].strip()
        old_name = account_name
        _rename_account(account_name, new_name)
        account_name = new_name
        notice = f"Renamed account {old_name!r} to {account_name!r}."
        if not sys.stdin.isatty():
            print(notice)

    if args.get("token"):
        old_profile = _load_accounts().accounts.get(account_name, AccountProfile())
        interactive = sys.stdin.isatty()
        token = _retry_value_error(
            lambda: _update_account_from_prompt(account_name, "token", args, announce=not interactive),
            interactive=interactive,
            reset=lambda: _clear_auth_options(args),
        )
        if token is None:
            return True, None
        if token is _SKIP_INPUT:
            args.pop("token", None)
            notice = _combine_notices(
                notice,
                f"Token update skipped for account {account_name!r}; saved token unchanged.",
            )
            if interactive:
                if _auth_account_actions(account_name, args, notice=notice) is None:
                    return args.get("account") is None, None
            else:
                print(notice)
            return False, None
        args.pop("token", None)
        if interactive:
            notice = _combine_notices(
                notice,
                _account_token_update_notice(account_name, old_profile),
            )
        if args.get("show_refresh_token"):
            print(token)
        if interactive:
            if _auth_account_actions(account_name, args, notice=notice) is None:
                return args.get("account") is None, None
        return False, None

    if args.get("name"):
        if sys.stdin.isatty():
            if _auth_account_actions(account_name, args, notice=notice) is None:
                return args.get("account") is None, None
        return False, None

    if sys.stdin.isatty():
        if _auth_account_actions(account_name, args, notice=notice) is None:
            return True, None
        return False, None

    token = _update_account_from_prompt(account_name, "token", args)
    if token is not None and args.get("show_refresh_token"):
        print(token)
    return False, None


def manage_accounts(args, emit=True):
    """List and manage saved accounts."""

    def report(message):
        if emit:
            print(message)
        return message

    if args.get("account_command") is None:
        if not sys.stdin.isatty():
            raise ValueError("Choose an account action with 'lidl-plus account --help'")
        _account_management_menu()
        return

    config = _load_accounts()
    if args["account_command"] == "list":
        names = _existing_account_names(config)
        for name in names:
            marker = " (default)" if name == config.default else ""
            print(f"{name}{marker}")
        return

    name = args.get("name")
    if args["account_command"] == "create":
        if not (name or "").strip():
            return report("Account creation skipped; no account name was provided.")
        _create_account(name, args.get("language", ""), args.get("country", ""))
        return report(_announce_account_created(name))
    elif args["account_command"] == "set-default":
        previous_default = _account_default_label(config)
        account_names = _existing_account_names(config)
        if len(account_names) == 1 and name == config.default:
            return report("Default account cannot be changed because there is only one account.")
        if name not in account_names:
            raise ValueError(f"Account {name!r} is not registered; authenticate it first")
        else:
            config.default = name
        _save_accounts(config)
        current_default = _account_default_label(config)
        change = _setting_change_message("default account", previous_default, current_default)
        return report(change or f"Default account remains {current_default!r}.")
    elif args["account_command"] == "rename":
        if not (args["new_name"] or "").strip():
            return report(f"Account name unchanged ({name!r}); rename skipped.")
        _rename_account(name, args["new_name"])
        return report(f"Renamed account {name!r} to {args['new_name']!r}.")
    elif args["account_command"] == "delete":
        if _confirm_account_deletion(name, args.get("yes", False)):
            _delete_account(name)
            return report(f"Deleted account {name!r}.")
        return report("Account deletion cancelled.")
    elif args["account_command"] == "set-token":
        if name not in _existing_account_names(config):
            raise ValueError(f"Account {name!r} is not registered")
        if not args["token"].strip():
            return report(f"Token update skipped for account {name!r}; saved token unchanged.")
        previous_country = config.accounts[name].country
        _save_token_value(args["token"], args["country"], name, args)
        message = f"Updated {args['country'].upper()} token for account {name!r}."
        change = _setting_change_message("country", previous_country, args["country"].upper())
        if change:
            message = f"{message}\nAccount {name!r}: {change}"
        return report(message)
    elif args["account_command"] in {"set-language", "set-country"}:
        setting = args["account_command"].removeprefix("set-")
        profile = config.accounts.get(name)
        previous = getattr(profile, setting) if profile is not None else None
        value = args[setting].strip()
        if not value:
            return report(_skipped_setting_message(name, setting, previous))
        current = value.lower() if setting == "language" else value.upper()
        _set_account_setting(name, setting, args[setting])
        change = _setting_change_message(setting, previous, current)
        if change:
            return report(f"Account {name!r}: {change}")
        return report(f"Account {name!r} already has {setting} {current!r}.")
    else:
        raise ValueError(f"Unsupported account command: {args['account_command']}")


def _account_management_menu():
    notice = None
    menu_open = True
    while menu_open:
        config = _load_accounts()
        names = _existing_account_names(config)
        labels = _account_selection_labels(names, config.default)
        account_choices = ["new account", *labels.values()]

        if notice is None:
            selected = _select_option("Choose an account to manage:", account_choices)
        else:
            selected = _select_option("Choose an account to manage:", account_choices, message=notice)
        notice = None
        if selected is None:
            menu_open = False
            continue
        if selected == "new account":
            name, notice = _retry_value_error(
                _create_account_from_prompt,
                interactive=True,
            )
            if name is None:
                continue
        else:
            name = next((account_name for account_name, label in labels.items() if label == selected), None)
            if name is None:
                raise ValueError(f"Unknown account selection: {selected}")
        notice = _account_actions_menu(name, notice)
    raise _GoBack


def _account_actions_menu(name: str, notice: str | None = None) -> str | None:
    def update_name() -> str | None:
        nonlocal name
        name, message = _retry_value_error(
            lambda: _rename_account_from_prompt(name),
            interactive=True,
        )
        return message

    def update_token() -> str | None:
        old_profile = _load_accounts().accounts.get(name, AccountProfile())
        token = _retry_value_error(
            lambda: _update_account_from_prompt(name, "token", announce=False),
            interactive=True,
        )
        if token is _SKIP_INPUT:
            return f"Token update skipped for account {name!r}; saved token unchanged."
        if token is not None:
            return _account_token_update_notice(name, old_profile)
        return None

    def set_default() -> str | None:
        return manage_accounts({"account_command": "set-default", "name": name}, emit=False)

    def update_setting(setting: str) -> str | None:
        result = _retry_value_error(
            lambda: _update_account_from_prompt(name, setting),
            interactive=True,
        )
        if result is not None and not isinstance(result, str):
            raise TypeError(f"Account setting update returned an invalid notice: {result!r}")
        return result

    def delete_account() -> str | None:
        if _confirm_account_deletion(name):
            return manage_accounts(
                {"account_command": "delete", "name": name, "yes": True},
                emit=False,
            )
        return "Account deletion cancelled."

    actions: dict[str, Callable[[], str | None] | None] = {
        "update name": update_name,
        "update token": update_token,
        "set default": set_default,
        "update language": lambda: update_setting("language"),
        "update country": lambda: update_setting("country"),
        "delete account": delete_account,
        "back": None,
    }
    choices = list(actions)
    action: str | None = "continue"
    while action not in {None, "back"}:
        if notice is None:
            action = _select_option(f"Manage account {name}:", choices)
        else:
            action = _select_option(f"Manage account {name}:", choices, message=notice)
        notice = None
        if action is None:
            return None
        if action not in actions:
            raise ValueError(f"Unknown account action: {action}")
        handler = actions[action]
        if handler is not None:
            notice = handler()
    return notice


def save_tickets(args):
    return run_save_tickets(args, lidl_plus_login, _save_account_refresh_token)


def _parse_api_datetime(value):
    return parse_api_datetime(value)


def _available_coupon(coupon, now):
    return available_coupon(coupon, now)


def activate_coupons(args):
    return run_activate_coupons(args, lidl_plus_login, _save_account_refresh_token)


def main():
    """Run the selected command."""
    should_restart = True
    while should_restart:
        should_restart = _run_command()


def _run_command():
    try:
        args = get_arguments()
        if args["command"] == "auth":
            authenticate(args)
        elif args["command"] == "account":
            manage_accounts(args)
        elif args["command"] == "receipt":
            save_tickets(args)
        elif args["command"] == "coupon":
            activate_coupons(args)
        return False
    except _GoBack:
        return not sys.argv[1:]


def start():
    """Console entry point."""
    try:
        main()
    except KeyboardInterrupt:
        print("Aborted.", file=sys.stderr)
    except WebBrowserException as error:
        print(f"Browser login failed: {error}", file=sys.stderr)
        raise SystemExit(101) from error
    except LoginError as error:
        print(f"Login failed: {error}", file=sys.stderr)
        raise SystemExit(102) from error
    except LegalTermsException as error:
        print(f"Legal terms not accepted: {error}", file=sys.stderr)
        raise SystemExit(103) from error
    except (requests.RequestException, ValueError, KeyError) as error:
        print(f"Request failed: {error}", file=sys.stderr)
        raise SystemExit(104) from error


if __name__ == "__main__":
    start()
