"""Typer-based argument parser for the Lidl Plus command-line interface."""

import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import typer
from typer.testing import CliRunner

COMMANDS = {
    "auth": "authenticate and save a token",
    "account": "manage account data",
    "receipt": "save receipts as JSON and HTML",
    "coupon": "list or activate coupons",
}

COMMAND_EXAMPLES = {
    "auth": "Example: enter an account name, then press Enter for default options.",
    "account": "Example: list or set-default <name>",
    "receipt": "Example: --all --output-dir receipts",
    "coupon": "Example: --all (activate every available coupon)",
}


app = typer.Typer(
    name="lidl-plus",
    help="Lidl Plus API",
    add_completion=True,
    no_args_is_help=True,
)
account_app = typer.Typer(name="account", help=COMMANDS["account"])


def _merge_common(
    args: dict[str, Any],
    ctx: typer.Context,
    params: dict[str, Any],
) -> dict[str, Any]:
    root = ctx.obj or {}
    for key in (
        "country",
        "language",
        "user",
        "password",
        "account",
        "token",
        "2fa",
        "token_file",
        "not_accept_legal_terms",
        "headless",
    ):
        value = params.get(key)
        if key in {"not_accept_legal_terms", "headless"} and value is False:
            value = None
        if value is not None:
            args[key] = value
        elif key in root:
            args[key] = root[key]
        elif key in {"not_accept_legal_terms", "headless"}:
            args[key] = False
    if "2fa" not in args:
        args["2fa"] = "phone"
    return args


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    country: Optional[str] = typer.Option(None, "-c", "--country", help="country (DE, BE, NL, AT, PL, ...)"),
    language: Optional[str] = typer.Option(None, "-l", "--language", help="language (de, en, fr, it, ...)"),
    user: Optional[str] = typer.Option(None, "-u", "--user", help="Lidl Plus login username"),
    password: Optional[str] = typer.Option(None, "-p", "--password", help="Lidl Plus login password"),
    account: Optional[str] = typer.Option(None, "--account", help="use this saved account"),
    token: Optional[str] = typer.Option(None, "--token", help="use or save a pasted authentication token"),
    two_fa: str = typer.Option("phone", "--2fa", help="choose two-factor authentication method"),
    token_file: Optional[Path] = typer.Option(None, "--token-file", help="override token file path"),
    not_accept_legal_terms: bool = typer.Option(
        False,
        "--not-accept-legal-terms",
        help="do not automatically accept legal term updates",
    ),
    headless: bool = typer.Option(
        False,
        "--headless",
        help="run browser login headlessly (may be blocked by anti-bot checks)",
    ),
):
    ctx.obj = {
        key: value
        for key, value in {
            "country": country,
            "language": language,
            "user": user,
            "password": password,
            "account": account,
            "token": token,
            "2fa": two_fa,
            "token_file": token_file,
            "not_accept_legal_terms": not_accept_legal_terms,
            "headless": headless,
        }.items()
        if value is not None and not (key in {"not_accept_legal_terms", "headless"} and value is False)
    }
    ctx.obj["command"] = None


@app.command("auth", help=COMMANDS["auth"])
def auth(
    ctx: typer.Context,
    account: Optional[str] = typer.Option(None, "--account", help="account name to authenticate"),
    show_refresh_token: bool = typer.Option(
        False,
        "--show-refresh-token",
        help="print the authentication token (sensitive; avoid shell logs)",
    ),
    name: Optional[str] = typer.Option(None, "--name", help="name for a new account"),
    delete: bool = typer.Option(False, "--delete", help="delete the selected account"),
    yes: bool = typer.Option(False, "--yes", help="confirm account deletion"),
    token: Optional[str] = typer.Option(None, "--token", help="paste token instead of browser login"),
    country: Optional[str] = typer.Option(None, "-c", "--country", help="country code"),
    language: Optional[str] = typer.Option(None, "-l", "--language", help="language code"),
    user: Optional[str] = typer.Option(None, "-u", "--user", help="Lidl Plus login username"),
    password: Optional[str] = typer.Option(None, "-p", "--password", metavar="XXX", help="Lidl Plus login password"),
    two_fa: Optional[str] = typer.Option(None, "--2fa", help="choose two-factor authentication method"),
    token_file: Optional[Path] = typer.Option(None, "--token-file", help="override token file path"),
    not_accept_legal_terms: bool = typer.Option(False, "--not-accept-legal-terms", help="do not automatically accept legal term updates"),
    headless: bool = typer.Option(False, "--headless", help="run browser login headlessly"),
):
    params = {
        "account": account,
        "token": token,
        "country": country,
        "language": language,
        "user": user,
        "password": password,
        "2fa": two_fa,
        "token_file": token_file,
        "not_accept_legal_terms": not_accept_legal_terms,
        "headless": headless,
    }
    args = _merge_common({"command": "auth"}, ctx, params)
    args["show_refresh_token"] = show_refresh_token
    args["delete"] = delete
    args["yes"] = yes
    if name is not None:
        args["name"] = name
    PARSED_ARGS["value"] = args


@account_app.callback(invoke_without_command=True)
def account(ctx: typer.Context):
    ctx.obj = dict(ctx.obj or {})
    ctx.obj["command"] = "account"
    ctx.obj["account_command"] = None
    PARSED_ARGS["value"] = {"command": "account", "account_command": None}


@account_app.command("list", help="list saved accounts")
def account_list(ctx: typer.Context):
    PARSED_ARGS["value"] = {"command": "account", "account_command": "list"}


@account_app.command("create", help="create an account without a token")
def account_create(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="new account name"),
    language: Optional[str] = typer.Option(None, "--language", help="account language"),
    country: Optional[str] = typer.Option(None, "--country", help="account country"),
):
    args = {"command": "account", "account_command": "create", "name": name}
    if language is not None:
        args["language"] = language
    if country is not None:
        args["country"] = country
    PARSED_ARGS["value"] = args


@account_app.command("set-default", help="choose the default account")
def account_set_default(name: str = typer.Argument(..., help="saved account name")):
    PARSED_ARGS["value"] = {"command": "account", "account_command": "set-default", "name": name}


@account_app.command("rename", help="rename a saved account")
def account_rename(
    name: str = typer.Argument(..., help="current account name"),
    new_name: str = typer.Argument(..., help="new account name"),
):
    PARSED_ARGS["value"] = {
        "command": "account",
        "account_command": "rename",
        "name": name,
        "new_name": new_name,
    }


@account_app.command("delete", help="delete a saved account and its tokens")
def account_delete(
    name: str = typer.Argument(..., help="saved account name"),
    yes: bool = typer.Option(False, "--yes", help="confirm account deletion"),
):
    PARSED_ARGS["value"] = {
        "command": "account",
        "account_command": "delete",
        "name": name,
        "yes": yes,
    }


@account_app.command("set-token", help="save a token to a saved account")
def account_set_token(
    name: str = typer.Argument(..., help="saved account name"),
    country: str = typer.Option(..., "--country", metavar="CC", help="country for this token"),
    token: str = typer.Option(..., "--token", help="authentication token"),
):
    PARSED_ARGS["value"] = {
        "command": "account",
        "account_command": "set-token",
        "name": name,
        "country": country,
        "token": token,
    }


@account_app.command("set-language", help="change an account's language")
def account_set_language(
    name: str = typer.Argument(..., help="saved account name"),
    language: Optional[str] = typer.Argument(None, help="language code"),
):
    args = {"command": "account", "account_command": "set-language", "name": name}
    if language is not None:
        args["language"] = language
    PARSED_ARGS["value"] = args


@account_app.command("set-country", help="change an account's country")
def account_set_country(
    name: str = typer.Argument(..., help="saved account name"),
    country: Optional[str] = typer.Argument(None, help="country code"),
):
    args = {"command": "account", "account_command": "set-country", "name": name}
    if country is not None:
        args["country"] = country
    PARSED_ARGS["value"] = args


app.add_typer(account_app, name="account")


@app.command("receipt", help=COMMANDS["receipt"])
def receipt(
    ctx: typer.Context,
    account: Optional[str] = typer.Option(None, "--account", help="use this saved account"),
    token: Optional[str] = typer.Option(None, "--token", help="temporary token for the guest account"),
    receipt_id: Optional[list[str]] = typer.Option(None, "-i", "--receipt-id", "--id", help="fetch (many) receipt by ID"),
    all_receipts: bool = typer.Option(False, "-a", "--all", help="fetch all receipts"),
    replace_existing: bool = typer.Option(False, "-r", "--replace-existing", help="replace existing receipt files"),
    limit: int = typer.Option(1, "-n", "--limit", help="number of recent receipts to fetch"),
    output_dir: Path = typer.Option(Path("out"), "-o", "--output-dir", help="output directory"),
    country: Optional[str] = typer.Option(None, "-c", "--country", help="country code"),
    language: Optional[str] = typer.Option(None, "-l", "--language", help="language code"),
    user: Optional[str] = typer.Option(None, "-u", "--user", help="Lidl Plus login username"),
    password: Optional[str] = typer.Option(None, "-p", "--password", metavar="XXX", help="Lidl Plus login password"),
    two_fa: Optional[str] = typer.Option(None, "--2fa", help="choose two-factor authentication method"),
    token_file: Optional[Path] = typer.Option(None, "--token-file", help="override token file path"),
    not_accept_legal_terms: bool = typer.Option(False, "--not-accept-legal-terms", help="do not automatically accept legal term updates"),
    headless: bool = typer.Option(False, "--headless", help="run browser login headlessly"),
):
    params = {
        "account": account,
        "token": token,
        "country": country,
        "language": language,
        "user": user,
        "password": password,
        "2fa": two_fa,
        "token_file": token_file,
        "not_accept_legal_terms": not_accept_legal_terms,
        "headless": headless,
    }
    args = _merge_common(
        {
            "command": "receipt",
            "receipt_id": receipt_id,
            "all": all_receipts,
            "replace_existing": replace_existing,
            "limit": limit,
            "output_dir": output_dir,
        },
        ctx,
        params,
    )
    PARSED_ARGS["value"] = args


@app.command("coupon", help=COMMANDS["coupon"])
def coupon(
    ctx: typer.Context,
    account: Optional[str] = typer.Option(None, "--account", help="use this saved account"),
    token: Optional[str] = typer.Option(None, "--token", help="temporary token for the guest account"),
    activate_all: bool = typer.Option(False, "-a", "--all", help="activate every available coupon"),
    country: Optional[str] = typer.Option(None, "-c", "--country", help="country code"),
    language: Optional[str] = typer.Option(None, "-l", "--language", help="language code"),
    user: Optional[str] = typer.Option(None, "-u", "--user", help="Lidl Plus login username"),
    password: Optional[str] = typer.Option(None, "-p", "--password", metavar="XXX", help="Lidl Plus login password"),
    two_fa: Optional[str] = typer.Option(None, "--2fa", help="choose two-factor authentication method"),
    token_file: Optional[Path] = typer.Option(None, "--token-file", help="override token file path"),
    not_accept_legal_terms: bool = typer.Option(False, "--not-accept-legal-terms", help="do not automatically accept legal term updates"),
    headless: bool = typer.Option(False, "--headless", help="run browser login headlessly"),
):
    params = {
        "account": account,
        "token": token,
        "country": country,
        "language": language,
        "user": user,
        "password": password,
        "2fa": two_fa,
        "token_file": token_file,
        "not_accept_legal_terms": not_accept_legal_terms,
        "headless": headless,
    }
    args = _merge_common({"command": "coupon", "all": activate_all}, ctx, params)
    PARSED_ARGS["value"] = args


PARSED_ARGS: dict[str, Any] = {"value": None}
_runner = CliRunner()


def get_arguments(
    argv: Optional[list[str]] = None,
    select_command: Optional[Callable[[], str]] = None,
) -> dict[str, Any]:
    """Parse Typer arguments and return the existing argument-dictionary shape."""
    argv = list(sys.argv[1:] if argv is None else argv)

    if not argv and sys.stdin.isatty():
        if select_command is None:
            raise RuntimeError("An interactive command selector is required")
        command = select_command()
        help_result = _runner.invoke(app, [command, "--help"])
        print("Available arguments:")
        print(help_result.stdout)
        print(COMMAND_EXAMPLES[command])
        try:
            extra_arguments = input(f"Additional arguments for {command} (optional): ")
        except EOFError:
            extra_arguments = ""
        try:
            argv = [command, *shlex.split(extra_arguments)]
        except ValueError as error:
            raise typer.BadParameter(f"invalid additional arguments: {error}") from error

    PARSED_ARGS["value"] = None
    result = _runner.invoke(app, argv)
    if any(argument in {"-h", "--help"} for argument in argv) and result.exit_code == 0:
        print(result.stdout, end="")
        raise SystemExit(0)
    if result.exit_code != 0:
        if result.exception is not None:
            raise SystemExit(result.exit_code)
        raise SystemExit(result.exit_code)
    if PARSED_ARGS["value"] is None:
        raise SystemExit(1)
    return PARSED_ARGS["value"]
