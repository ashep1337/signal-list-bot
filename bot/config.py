"""Configuration loading for the Signal Lists bot and Web UI."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re

from bot.models import (
    DEFAULT_CLEAR_KEYWORDS,
    DEFAULT_GROCERY_LIST_KEYWORDS,
    DEFAULT_HELP_KEYWORDS,
    parse_keyword_csv,
)

E164_RE = re.compile(r"^\+\d{7,15}$")


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    parsed = int(value.strip())
    if parsed <= 0 or parsed > 65535:
        raise ValueError(f"Port out of range: {parsed}")
    return parsed


@dataclass(frozen=True)
class BotConfig:
    """Runtime settings loaded from environment variables.

    Phone number and target groups are optional here because they can be
    linked and managed dynamically through the built-in Web UI.
    """

    phone_number: str | None = None
    signal_api_url: str = "http://signal-api:8080"
    db_path: str = "/data/grocery.db"
    web_host: str = "0.0.0.0"
    web_port: int = 8090
    device_name: str = "signal-lists"
    # Optional seed settings (applied once when migrating from env-only configs)
    group_name: str | None = None
    group_id: str | None = None
    allow_note_to_self: bool = False
    list_keywords: tuple[str, ...] = DEFAULT_GROCERY_LIST_KEYWORDS
    clear_keywords: tuple[str, ...] = DEFAULT_CLEAR_KEYWORDS
    help_keywords: tuple[str, ...] = DEFAULT_HELP_KEYWORDS
    send_add_confirmation: bool = True
    item_delimiter: str = ","
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> BotConfig:
        """Load and validate configuration from process environment variables."""
        raw_phone = os.environ.get("SIGNAL_PHONE_NUMBER", "").strip()
        phone_number: str | None = None
        if raw_phone:
            if not E164_RE.match(raw_phone):
                raise ValueError(
                    "SIGNAL_PHONE_NUMBER must be in E.164 format (for example, +15551234567)."
                )
            phone_number = raw_phone

        signal_api_url = os.environ.get("SIGNAL_API_URL", "http://signal-api:8080").strip().rstrip("/")
        if not signal_api_url.startswith(("http://", "https://")):
            raise ValueError("SIGNAL_API_URL must start with http:// or https://.")

        list_kw_raw = os.environ.get("LIST_KEYWORDS")
        clear_kw_raw = os.environ.get("CLEAR_KEYWORDS")
        help_kw_raw = os.environ.get("HELP_KEYWORDS")

        raw_delim = os.environ.get("ITEM_DELIMITER")
        if raw_delim is not None:
            item_delimiter = raw_delim.strip()
        else:
            item_delimiter = "," if _parse_bool(os.environ.get("SPLIT_COMMAS"), True) else ""

        return cls(
            phone_number=phone_number,
            signal_api_url=signal_api_url,
            db_path=os.environ.get("DB_PATH", "/data/grocery.db").strip() or "/data/grocery.db",
            web_host=os.environ.get("WEB_UI_HOST", "0.0.0.0").strip() or "0.0.0.0",
            web_port=_parse_int(os.environ.get("WEB_UI_PORT"), 8090),
            device_name=os.environ.get("SIGNAL_DEVICE_NAME", "signal-lists").strip() or "signal-lists",
            group_name=os.environ.get("SIGNAL_GROUP_NAME", "").strip() or None,
            group_id=os.environ.get("SIGNAL_GROUP_ID", "").strip() or None,
            allow_note_to_self=_parse_bool(os.environ.get("ALLOW_NOTE_TO_SELF"), False),
            list_keywords=(
                parse_keyword_csv(list_kw_raw)
                if list_kw_raw and list_kw_raw.strip()
                else DEFAULT_GROCERY_LIST_KEYWORDS
            ),
            clear_keywords=(
                parse_keyword_csv(clear_kw_raw)
                if clear_kw_raw and clear_kw_raw.strip()
                else DEFAULT_CLEAR_KEYWORDS
            ),
            help_keywords=(
                parse_keyword_csv(help_kw_raw)
                if help_kw_raw and help_kw_raw.strip()
                else DEFAULT_HELP_KEYWORDS
            ),
            send_add_confirmation=_parse_bool(os.environ.get("SEND_ADD_CONFIRMATION"), True),
            item_delimiter=item_delimiter,
            log_level=os.environ.get("LOG_LEVEL", "INFO").strip().upper() or "INFO",
        )
