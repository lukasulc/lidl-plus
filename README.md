# Python Lidl Plus API

This fork builds on [Andre Basche's original `lidl-plus` project](https://github.com/Andre0512/lidl-plus).
Its updates are based on reports from that repository's users and additional research by this fork's maintainer.

> [!WARNING]
> This unofficial package uses reverse-engineered Lidl Plus endpoints. It is not affiliated with Lidl, and private
> endpoints can change without notice.

> [!NOTE]
> Working as of 25/09/2026

Fetch digital receipts, list coupons, and activate or deactivate coupons from Python or the command line.

Python 3.10 or newer is required.

## Installation

> [!IMPORTANT]
> The `lidl-plus` release on PyPI is maintained separately and does not include this fork's changes. Install this fork
> from its GitHub source instead.

Clone and install the base client:

```bash
git clone https://github.com/yagueto/lidl-plus.git
cd lidl-plus
python -m venv .venv
.venv/bin/pip install -e .
```

Install browser authentication support when you need to obtain a token:

```bash
.venv/bin/pip install -e ".[auth]"
```

The authentication extra uses Selenium 4 and Selenium Manager. It no longer depends on Selenium Wire, a separately
downloaded driver, `oic`, or the old Blinker compatibility pin. Install Chrome, Edge, or Firefox before authenticating.

For a development checkout:

```bash
.venv/bin/pip install -r requirements.txt -r requirements_dev.txt
```

## Authentication

Running `lidl-plus` without arguments opens an interactive command menu. Choose `auth`, `account`, `receipt`, or
`coupon`, then enter any optional arguments for that command (for example, `--all --limit 10` for receipts). Missing
login details such as language and country are still prompted for when needed.

Lidl authentication uses OAuth 2.0 with PKCE. The command opens a visible browser because Lidl's current login page
uses browser device checks and reCAPTCHA. Complete any challenge in the opened window. For Poland, the browser first
opens `https://www.lidl.pl/mla`; the resulting `authToken` is used directly for Poland's web API and is saved instead
of a refresh token.

```bash
lidl-plus --language de --country AT auth
```

In an interactive terminal, `auth`, `receipt`, and `coupon` show an account menu. Use the arrow keys or a number to
choose an account. `guest` is the first option for receipts and coupons; its token is used only for the current run
and can be pasted or obtained through browser login. The `auth` menu offers `new` and saved account names, but no
guest or default option. Creating an account in the auth flow asks for its name, then lets you authenticate in the
browser or paste a token. Choosing an existing account opens a menu to update its name, update its token, delete it
(with confirmation), or exit. After an update or a cancelled deletion, the account menu is shown again. The current
default is shown as a `(default)` label next to its account name; it is not a separate account. The first saved account
becomes the default; later account additions leave the default unchanged unless you select a
different one with `account set-default`. Existing standalone token files are not automatically loaded as accounts;
create and authenticate a named account to use its saved token.

Each saved account stores its language and country, which are used when running commands without explicit
`--language` or `--country` overrides. `lidl-plus account` first asks which account to manage. Choose `new account`
to create an account by entering its name, language, and country; this does not authenticate or add a token. After
choosing an account, you can update its name, token, language, country, or default status, or delete it.

Backspace goes back from interactive menus without applying a pending action. The same menus accept `back` when
entered as numbered text choices.

```bash
lidl-plus account list
lidl-plus account create personal --language de --country AT
lidl-plus account set-default personal
lidl-plus account rename personal household
lidl-plus account set-token household --country AT --token TOKEN
lidl-plus account set-language household en
lidl-plus account set-country household PL
lidl-plus account delete household --yes
```

Tokens supplied as command-line values may be visible in shell history or process listings; prefer the interactive
paste-token selection when possible.

The `account` command without arguments opens a repeatable menu for listing accounts, changing the default, renaming,
updating a token, deleting (with confirmation), or exiting. When commands run without an interactive terminal, they
use the saved default automatically; `--account` selects a different saved account, and `--account guest` selects the
temporary account. Auth workflows can also be specified with command-line options:

```bash
lidl-plus --account personal --language de --country AT receipt
lidl-plus receipt --account household
lidl-plus auth --account new --name personal --country AT --language de
lidl-plus auth --account personal --name household
lidl-plus auth --account household --delete --yes
```

Token replacement can also be performed with `account set-token NAME --country CC --token TOKEN`.

Each account has separate country-specific token files with owner-only permissions. Account names and the default
selection are stored in `~/.config/lidl-plus/accounts.json`.

Poland's `authToken` is stored separately from refresh tokens. Use `--token-file` to override the selected account's
country-specific token path. To explicitly print the sensitive token, use
`auth --show-refresh-token`; avoid doing so in shells that record command output. `--headless` is available, but Lidl
may reject headless browser sessions.

Python authentication:

```python
from lidlplus import LidlPlusApi

lidl = LidlPlusApi(language="de", country="AT")
lidl.login(
    login="name@example.com",
    password="password",
    method="e",
    verify_token_func=lambda: input("Verification code: "),
)
# Persist lidl.refresh_token securely; do not print or log it.
```

For Poland, pass a saved web token as `auth_token`:

```python
lidl = LidlPlusApi("pl", "PL", auth_token="...")
```

Use `method="p"` for a phone-number login. Browser authentication is only required to obtain the initial token.

## Receipts

Save the newest receipt:

```bash
lidl-plus --language de --country AT receipt
```

Save a specific number or every receipt:

```bash
lidl-plus --language de --country AT receipt --limit 10
lidl-plus --language de --country AT receipt --all --output-dir receipts
lidl-plus --language de --country AT receipt --receipt-ids RECEIPT_IDS
lidl-plus --language de --country AT receipt --replace-existing
```

The command saves each receipt's details as `<receipt-id>.json` and printable HTML as
`<receipt-id>.html` when the API provides it. Existing JSON files are left untouched and are not fetched again.
Each run is appended to `run-history.json` with its timestamp, receipt IDs, total, and IDs fetched during that run.

Python:

```python
from lidlplus import LidlPlusApi

lidl = LidlPlusApi("de", "AT", refresh_token="...")
for receipt in lidl.tickets():
    detail = lidl.ticket(receipt["id"])
    print(detail)

# Persist lidl.refresh_token securely after authenticated calls because Lidl rotates refresh tokens.
```

The receipt detail call tries the v2 endpoint first and falls back to v3 for countries where v2 rejects receipt IDs.

## Coupons

List coupons:

```bash
lidl-plus --language de --country AT coupon
```

Activate every currently valid, inactive coupon:

```bash
lidl-plus --language de --country AT coupon --all
```

Python:

```python
from lidlplus import LidlPlusApi

lidl = LidlPlusApi("de", "AT", refresh_token="...")
coupons = lidl.coupons()

for section in coupons.get("sections", []):
    for coupon in section.get("promotions", []):
        print(coupon["title"], coupon["id"])

lidl.activate_coupon("coupon-id")
lidl.deactivate_coupon("coupon-id")
```

Coupon calls use the current `/app/api` routes and send the required `Country` header.

## Development

```bash
.venv/bin/python -m pytest
.venv/bin/flake8 lidlplus tests setup.py --max-line-length=120
.venv/bin/pylint --max-line-length=120 lidlplus
.venv/bin/mypy lidlplus
.venv/bin/black --check --line-length=120 lidlplus tests setup.py
.venv/bin/python -m build
```
