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

Running `lidl-plus` without arguments opens an interactive command menu. Choose `auth`, `receipt`, or `coupon`, then
enter any optional arguments for that command (for example, `--all --limit 10` for receipts). Missing login details
such as language and country are still prompted for when needed.

Lidl authentication uses OAuth 2.0 with PKCE. The command opens a visible browser because Lidl's current login page
uses browser device checks and reCAPTCHA. Complete any challenge in the opened window. For Poland, the browser
opens `https://www.lidl.pl/` and clicks `Moje konto`. The resulting `authToken` is used directly for Poland's web
API and is saved instead of a refresh token.

```bash
lidl-plus --language de --country AT auth
```

For Poland, the e-commerce OIDC login is selected automatically. Use `--login-strategy native` to select the legacy
native-app flow:

```bash
lidl-plus --language pl --country PL auth
```

The e-commerce strategy uses `PolandEcommerceClient` and the `www.lidl.pl/user-api/signin-oidc` redirect. It
opens `https://www.lidl.pl/`, clicks the `Moje konto` (`/mla/`) link, and reads OIDC parameters from the resulting
redirect. When a cookie consent banner appears, the browser rejects optional cookies. After the callback, the
`authToken` response cookie is saved as the Poland API token. The strategy is only available for Poland.

Refresh tokens are saved with owner-only permissions to:

```text
~/.config/lidl-plus/refresh_token
```

Poland's `authToken` is stored separately at `~/.config/lidl-plus/pl_auth_token`, so selecting another country
continues to use its existing refresh-token flow. The Poland token is valid for about seven months. Use `--token-file`
to override the country-specific default. To explicitly print the sensitive token, use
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
