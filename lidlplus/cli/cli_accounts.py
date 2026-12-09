"""Account registry and token persistence for the Lidl Plus CLI."""

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AccountProfile:
    tokens: dict[str, str] = field(default_factory=dict)
    language: str | None = None
    country: str | None = None


@dataclass
class AccountConfig:
    default: str | None = None
    accounts: dict[str, AccountProfile] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "default": self.default,
            "accounts": {
                name: {
                    **(
                        {"language": profile.language}
                        if profile.language is not None
                        else {}
                    ),
                    **(
                        {"country": profile.country}
                        if profile.country is not None
                        else {}
                    ),
                    "tokens": profile.tokens,
                }
                for name, profile in self.accounts.items()
            },
        }


def _decode_profile(name: str, value: object, path: Path) -> AccountProfile:
    if not isinstance(value, dict):
        raise ValueError(f"Invalid account entry in {path}")
    unknown_fields = value.keys() - {"tokens", "language", "country"}
    if unknown_fields:
        raise ValueError(
            f"Unknown account fields for {name!r}: {', '.join(sorted(unknown_fields))}"
        )

    raw_tokens = value.get("tokens", {})
    if not isinstance(raw_tokens, dict):
        raise ValueError(f"Invalid token paths for account {name!r}")
    tokens: dict[str, str] = {}
    for country, token_file in raw_tokens.items():
        if (
            not isinstance(country, str)
            or not country
            or not isinstance(token_file, str)
            or not token_file
        ):
            raise ValueError(f"Invalid token paths for account {name!r}")
        tokens[country] = token_file

    settings: dict[str, str | None] = {}
    for field_name in ("language", "country"):
        setting = value.get(field_name)
        if setting is not None and (
            not isinstance(setting, str) or not setting.strip()
        ):
            raise ValueError(f"Invalid language or country for account {name!r}")
        settings[field_name] = setting
    return AccountProfile(tokens=tokens, **settings)


def _decode_config(value: object, path: Path) -> AccountConfig:
    if (
        not isinstance(value, dict)
        or "default" not in value
        or not isinstance(value.get("accounts"), dict)
    ):
        raise ValueError(f"Invalid account configuration in {path}")
    default = value["default"]
    if default is not None and not isinstance(default, str):
        raise ValueError(f"Invalid default account in {path}")

    accounts: dict[str, AccountProfile] = {}
    for name, profile in value["accounts"].items():
        if not isinstance(name, str) or not name or name == "default":
            raise ValueError(f"Invalid account entry in {path}")
        accounts[name] = _decode_profile(name, profile, path)
    if default is not None and default not in accounts:
        raise ValueError(f"Default account {default!r} is not registered in {path}")
    return AccountConfig(default=default, accounts=accounts)


class AccountStore:
    """Manage saved account profiles and their country-specific token files."""

    def __init__(self, token_directory, default_token_file, api_type):
        self.token_directory = Path(token_directory)
        self.default_token_file = Path(default_token_file)
        self.api_type = api_type

    def config_path(self) -> Path:
        return self.token_directory / "accounts.json"

    def country_token_file(self, country: str, token_file: Path | None = None) -> Path:
        if token_file is not None:
            return Path(token_file).expanduser()
        if self.api_type.uses_refresh_token_for(country):
            return self.default_token_file
        return self.token_directory / f"{country.lower()}_auth_token"

    def load(self) -> AccountConfig:
        path = self.config_path()
        if not path.is_file():
            return AccountConfig()

        return _decode_config(json.loads(path.read_text(encoding="utf-8")), path)

    def save(self, config: AccountConfig) -> None:
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as account_stream:
            json.dump(config.to_dict(), account_stream, ensure_ascii=False, indent=2)
            account_stream.write("\n")
        path.chmod(0o600)

    def existing_names(self, config: AccountConfig | None = None) -> list[str]:
        config = config or self.load()
        return sorted(config.accounts)

    def create(self, name, language="", country=""):
        name = name.strip()
        language = (language or "").strip().lower() or None
        country = (country or "").strip().upper() or None
        if not name or name in {"guest", "new", "default", "new account"}:
            raise ValueError("Account name must not be empty or reserved")

        config = self.load()
        if name in config.accounts:
            raise ValueError(f"Account {name!r} already exists")
        config.accounts[name] = AccountProfile(
            tokens={}, language=language, country=country
        )
        if config.default is None:
            config.default = name
        self.save(config)

    def set_setting(self, name, setting, value):
        if setting not in {"language", "country"}:
            raise ValueError(f"Unsupported account setting: {setting}")
        value = value.strip()
        if not value:
            raise ValueError(f"Account {setting} must not be empty")
        config = self.load()
        if name not in config.accounts:
            raise ValueError(f"Account {name!r} is not registered")
        profile = config.accounts[name]
        if setting == "language":
            profile.language = value.lower()
        else:
            profile.country = value.upper()
        self.save(config)

    def account_token_file(self, country, account_name, token_file=None):
        if token_file is not None:
            return Path(token_file).expanduser()

        config = self.load()
        profile = config.accounts.get(account_name)
        configured_path = (
            profile.tokens.get(country.upper()) or profile.tokens.get("*")
            if profile is not None
            else None
        )
        if configured_path:
            return Path(configured_path).expanduser()

        account_id = hashlib.sha256(account_name.encode("utf-8")).hexdigest()
        return (
            self.token_directory
            / "accounts"
            / account_id
            / self.country_token_file(country).name
        )

    def delete(self, name):
        config = self.load()
        if name not in config.accounts:
            raise ValueError(f"Account {name!r} is not registered")

        profile = config.accounts.pop(name)
        token_paths = {Path(path).expanduser() for path in profile.tokens.values()}
        retained_paths = {
            Path(path).expanduser()
            for remaining_profile in config.accounts.values()
            for path in remaining_profile.tokens.values()
        }
        for token_path in token_paths - retained_paths:
            token_path.unlink(missing_ok=True)

        if config.default == name:
            remaining = self.existing_names(config)
            config.default = remaining[0] if remaining else None
        self.save(config)

    def rename(self, name, new_name):
        new_name = new_name.strip()
        if not new_name or new_name in {"guest", "new", "default", "new account"}:
            raise ValueError("Account name must not be empty or reserved")
        config = self.load()
        if name not in config.accounts:
            raise ValueError(f"Account {name!r} is not registered")
        if new_name in config.accounts:
            raise ValueError(f"Account {new_name!r} already exists")
        config.accounts[new_name] = config.accounts.pop(name)
        if config.default == name:
            config.default = new_name
        self.save(config)

    def save_token_value(
        self, token, country, account_name, token_file=None, language=None
    ):
        if not token.strip():
            raise ValueError("Authentication token must not be empty")
        config = self.load()
        path = self.account_token_file(country, account_name, token_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as token_stream:
            token_stream.write(f"{token.strip()}\n")
        path.chmod(0o600)

        profile = config.accounts.setdefault(account_name, AccountProfile())
        profile.tokens[country.upper()] = str(path.resolve())
        profile.country = country.upper()
        if language:
            profile.language = language.strip().lower()
        if config.default is None:
            config.default = account_name
        self.save(config)
