#!/usr/bin/env python3
"""Lidl Plus command-line tool."""

import argparse
import hashlib
import json
import os
import shlex
import sys
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

import requests

from lidlplus import LidlPlusApi
from lidlplus.exceptions import LegalTermsException, LoginError, WebBrowserException

DEFAULT_TOKEN_FILE = Path.home() / ".config" / "lidl-plus" / "refresh_token"
TOKEN_DIRECTORY = Path.home() / ".config" / "lidl-plus"
COMMANDS = {
    "auth": "authenticate and save a token",
    "account": "list accounts or set the default account",
    "receipt": "save receipts as JSON and HTML",
    "coupon": "list or activate coupons",
}
COMMAND_EXAMPLES = {
    "auth": "Example: enter an account name, then press Enter for default options.",
    "account": "Example: list or set-default <name>",
    "receipt": "Example: --all --output-dir receipts",
    "coupon": "Example: --all (activate every available coupon)",
}


def _get_password(prompt):
    if sys.version_info >= (3, 14):
        return getpass(prompt, echo_char="*")
    return getpass(prompt)


def _select_command():
    """Prompt for a command when the CLI is started without arguments."""
    commands = list(COMMANDS)
    print("Choose a command:")
    for index, command in enumerate(commands, start=1):
        print(f"  {index}. {command} - {COMMANDS[command]}")

    while True:
        try:
            choice = input("Command (number or name, q to quit): ").strip()
        except EOFError:
            raise SystemExit(0) from None
        if choice.lower() in {"q", "quit"}:
            raise SystemExit(0)
        if choice in COMMANDS:
            return choice
        if choice.isdecimal() and 1 <= int(choice) <= len(commands):
            return commands[int(choice) - 1]
        print("Invalid choice. Select a listed command or enter q to quit.")


def get_arguments(argv=None):
    """Return parsed command-line arguments."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="lidl-plus",
        description="Lidl Plus API",
        formatter_class=lambda prog: argparse.HelpFormatter(prog, max_help_position=28),
    )
    parser.add_argument("-c", "--country", metavar="CC", help="country (DE, BE, NL, AT, PL, ...)")
    parser.add_argument("-l", "--language", metavar="LANG", help="language (de, en, fr, it, ...)")
    parser.add_argument("-u", "--user", help="Lidl Plus login username")
    parser.add_argument("-p", "--password", metavar="XXX", help="Lidl Plus login password")
    parser.add_argument("--account", help="use this saved account, or name the account during authentication")
    parser.add_argument(
        "--2fa",
        choices=["phone", "email"],
        default="phone",
        help="choose two-factor authentication method",
    )
    parser.add_argument(
        "--token-file",
        type=Path,
        default=None,
        help="read and update the authentication token in this file",
    )
    parser.add_argument(
        "--not-accept-legal-terms",
        help="do not automatically accept legal term updates",
        action="store_true",
    )
    parser.add_argument(
        "--headless",
        help="run browser login headlessly (may be blocked by anti-bot checks)",
        action="store_true",
    )

    subparsers = parser.add_subparsers(title="commands", metavar="command", dest="command", required=True)
    auth = subparsers.add_parser("auth", help=COMMANDS["auth"])
    auth.add_argument(
        "--account",
        default=argparse.SUPPRESS,
        help="account name to authenticate",
    )
    auth.add_argument(
        "--show-refresh-token",
        action="store_true",
        help="print the authentication token (sensitive; avoid shell logs)",
    )
    auth.add_argument(
        "--default",
        dest="make_default",
        action="store_true",
        help="make this account the default account",
    )

    account = subparsers.add_parser("account", help=COMMANDS["account"])
    account_commands = account.add_subparsers(dest="account_command", required=True)
    account_commands.add_parser("list", help="list saved accounts")
    set_default = account_commands.add_parser("set-default", help="choose the default account")
    set_default.add_argument("name", help="saved account name")

    receipt = subparsers.add_parser("receipt", help=COMMANDS["receipt"])
    receipt.add_argument("--account", default=argparse.SUPPRESS, help="use this saved account")
    receipt.add_argument("-a", "--all", help="fetch all receipts", action="store_true")
    receipt.add_argument("-n", "--limit", type=int, default=1, help="number of recent receipts to fetch")
    receipt.add_argument("-o", "--output-dir", type=Path, default=Path("out"), help="output directory")

    coupon = subparsers.add_parser("coupon", help=COMMANDS["coupon"])
    coupon.add_argument("--account", default=argparse.SUPPRESS, help="use this saved account")
    coupon.add_argument("-a", "--all", help="activate every available coupon", action="store_true")

    if not argv and sys.stdin.isatty():
        command = _select_command()
        print("Available arguments:")
        subparsers.choices[command].print_help()
        print(COMMAND_EXAMPLES[command])
        try:
            extra_arguments = input(f"Additional arguments for {command} (optional): ")
        except EOFError:
            extra_arguments = ""
        try:
            argv = [command, *shlex.split(extra_arguments)]
        except ValueError as error:
            parser.error(f"invalid additional arguments: {error}")

    return vars(parser.parse_args(argv))


def _country_token_file(args, country):
    if args.get("token_file") is not None:
        return args["token_file"].expanduser()
    if LidlPlusApi.uses_refresh_token_for(country):
        return DEFAULT_TOKEN_FILE
    return TOKEN_DIRECTORY / f"{country.lower()}_auth_token"


def _account_config_path():
    return TOKEN_DIRECTORY / "accounts.json"


def _has_legacy_default_token():
    return DEFAULT_TOKEN_FILE.is_file() or any(TOKEN_DIRECTORY.glob("*_auth_token"))


def _load_accounts():
    path = _account_config_path()
    if not path.is_file():
        return {"default": None, "accounts": {}}

    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or "default" not in config or not isinstance(config.get("accounts"), dict):
        raise ValueError(f"Invalid account configuration in {path}")
    default = config.get("default")
    if default is not None and not isinstance(default, str):
        raise ValueError(f"Invalid default account in {path}")
    for name, profile in config["accounts"].items():
        if not isinstance(name, str) or not name or not isinstance(profile, dict):
            raise ValueError(f"Invalid account entry in {path}")
        tokens = profile.get("tokens", {})
        if not isinstance(tokens, dict) or any(
            not isinstance(country, str) or not country or not isinstance(token_file, str) or not token_file
            for country, token_file in tokens.items()
        ):
            raise ValueError(f"Invalid token paths for account {name!r} in {path}")
    if default is not None and default not in config["accounts"]:
        raise ValueError(f"Default account {default!r} is not registered in {path}")
    return config


def _save_accounts(config):
    path = _account_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as account_stream:
        json.dump(config, account_stream, ensure_ascii=False, indent=2)
        account_stream.write("\n")
    path.chmod(0o600)


def _account_name(args, prompt=False):
    config = _load_accounts()
    name = args.get("account")
    if name is None and prompt:
        name = input("Account name: ")
    if name is None:
        name = config["default"]
        if name is None:
            if len(config["accounts"]) == 1:
                name = next(iter(config["accounts"]))
            elif len(config["accounts"]) > 1:
                raise ValueError("Choose an account with --account or set a default with 'account set-default'")
            else:
                name = "default"

    name = name.strip()
    if not name:
        raise ValueError("Account name must not be empty")
    if not prompt and args.get("command") != "auth" and name != "default" and name not in config["accounts"]:
        raise ValueError(f"Account {name!r} is not registered; authenticate it first")
    return name


def _account_token_file(args, country, account_name):
    if args.get("token_file") is not None:
        return args["token_file"].expanduser()

    config = _load_accounts()
    profile = config["accounts"].get(account_name, {})
    configured_path = profile.get("tokens", {}).get(country.upper())
    if configured_path:
        return Path(configured_path).expanduser()
    if account_name == "default":
        return _country_token_file({}, country)

    account_id = hashlib.sha256(account_name.encode("utf-8")).hexdigest()
    return TOKEN_DIRECTORY / "accounts" / account_id / _country_token_file({}, country).name


def _save_account_refresh_token(api, args, account_name=None):
    account_name = account_name or args.get("account") or _account_name(args)
    if not api.credential_token:
        return
    token_file = _account_token_file(args, api.country, account_name)
    _save_refresh_token(api, token_file)

    config = _load_accounts()
    profile = config["accounts"].setdefault(account_name, {"tokens": {}})
    profile.setdefault("tokens", {})[api.country.upper()] = str(token_file.resolve())
    if (
        config["default"] is None
        and account_name != "default"
        and not args.get("make_default")
        and _has_legacy_default_token()
    ):
        config["accounts"].setdefault("default", {"tokens": {}})
        config["default"] = "default"
    elif config["default"] is None or args.get("make_default"):
        config["default"] = account_name
    _save_accounts(config)


def _stored_refresh_token(args, country=None):
    account_name = _account_name(args)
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
    """Return an authenticated client."""
    account_name = _account_name(args, prompt=args.get("command") == "auth")
    args["account"] = account_name
    if args.get("command") != "auth":
        print(f"Using account: {account_name}")
    language = args.get("language") or input("Enter your language (de, en, ...): ")
    country = args.get("country") or input("Enter your country (DE, AT, PL, ...): ")
    saved_token = _stored_refresh_token(args, country)
    if saved_token:
        return LidlPlusApi(language, country, saved_token)

    login_method = input("Login with email or phone number? ([e]mail / [p]hone): ").lower()
    if login_method not in {"e", "p"}:
        raise LoginError('Login method must be "e" or "p"')

    prompt = "Enter your Lidl Plus email: " if login_method == "e" else "Enter your Lidl Plus phone number: "
    username = args.get("user") or input(prompt)
    password = args.get("password") or _get_password("Enter your Lidl Plus password: ")
    api = LidlPlusApi(language, country)
    verification_prompt = f"Enter the verification code you received via {args['2fa']}: "
    api.login(
        username,
        password,
        login_method,
        verify_token_func=lambda: input(verification_prompt),
        verify_mode=args["2fa"],
        headless=args["headless"],
        accept_legal_terms=not args["not_accept_legal_terms"],
    )
    return api


def authenticate(args):
    """Authenticate and save the country-specific token."""
    args["account"] = _account_name(args, prompt=True)
    api = lidl_plus_login(args)
    _save_account_refresh_token(api, args)
    if args["show_refresh_token"]:
        print(api.credential_token)
    else:
        print(f"Authentication successful for account {args['account']!r}. Token saved.")


def manage_accounts(args):
    """List saved accounts or set the default account."""
    config = _load_accounts()
    if args["account_command"] == "list":
        names = set(config["accounts"])
        if config["default"] is not None:
            names.add(config["default"])
        if not names:
            names.add("default")
        for name in sorted(names):
            marker = (
                " (default)" if name == config["default"] or (config["default"] is None and name == "default") else ""
            )
            print(f"{name}{marker}")
        return

    name = args["name"]
    if name != "default" and name not in config["accounts"]:
        raise ValueError(f"Account {name!r} is not registered; authenticate it first")
    config["accounts"].setdefault(name, {"tokens": {}})
    config["default"] = name
    _save_accounts(config)
    print(f"Default account set to {name!r}.")


def save_tickets(args):
    """Save recent receipt details to disk."""
    if args["limit"] < 1:
        raise ValueError("--limit must be at least 1")

    api = lidl_plus_login(args)
    tickets = api.tickets()
    selected = tickets if args["all"] else tickets[: args["limit"]]
    output_dir = args["output_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)

    fetched_ids = []
    for ticket in selected:
        receipt_path = output_dir / f"{ticket['id']}.json"
        if receipt_path.is_file():
            continue

        detail = api.ticket(ticket["id"])
        fetched_ids.append(ticket["id"])
        receipt_path.write_text(
            json.dumps(detail, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        receipt_html = detail.get("htmlPrintedReceipt")
        if receipt_html:
            (output_dir / f"{ticket['id']}.html").write_text(receipt_html, encoding="utf-8")

    history_path = output_dir / "run-history.json"
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
    history.append(
        {
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "total_receipts": len(selected),
            "receipt_ids": [ticket["id"] for ticket in selected],
            "fetched_receipt_ids": fetched_ids,
        }
    )
    history_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    _save_account_refresh_token(api, args)
    print(f"Saved {len(fetched_ids)} receipt(s) to {output_dir}")


def _parse_api_datetime(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _available_coupon(coupon, now):
    if coupon.get("isActivated"):
        return False
    validity = coupon.get("validity", {})
    starts_at = validity.get("start")
    ends_at = validity.get("end")
    return (not starts_at or _parse_api_datetime(starts_at) <= now) and (
        not ends_at or _parse_api_datetime(ends_at) >= now
    )


def activate_coupons(args):
    """List coupons or activate all currently available coupons."""
    api = lidl_plus_login(args)
    coupons = api.coupons()
    if not args["all"]:
        print(json.dumps(coupons, ensure_ascii=False, indent=2))
        _save_account_refresh_token(api, args)
        return

    activated = 0
    now = datetime.now(timezone.utc)
    for section in coupons.get("sections", []):
        for coupon in section.get("promotions", []):
            if _available_coupon(coupon, now):
                api.activate_coupon(coupon["id"])
                activated += 1

    _save_account_refresh_token(api, args)
    print(f"Activated {activated} coupon(s)")


def main():
    """Run the selected command."""
    args = get_arguments()
    if args["command"] == "auth":
        authenticate(args)
    elif args["command"] == "account":
        manage_accounts(args)
    elif args["command"] == "receipt":
        save_tickets(args)
    elif args["command"] == "coupon":
        activate_coupons(args)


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
