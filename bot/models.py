"""Shared data models and per-list defaults with no external runtime dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_CLEAR_KEYWORDS: tuple[str, ...] = ("clear", "!clear", "/clear", "done")
DEFAULT_HELP_KEYWORDS: tuple[str, ...] = ("help", "!help", "/help", "?")
DEFAULT_GROCERY_LIST_KEYWORDS: tuple[str, ...] = ("list", "!list", "/list", "groceries", "show")
DEFAULT_TODO_LIST_KEYWORDS: tuple[str, ...] = ("list", "!list", "/list", "todo", "tasks", "show")
DEFAULT_GENERIC_LIST_KEYWORDS: tuple[str, ...] = ("list", "!list", "/list", "show")


def parse_accounts_payload(payload: Any) -> list[str]:
    """Extract account identifiers from GET /v1/accounts (supports strings or dicts)."""
    if not isinstance(payload, list):
        return []
    accounts: list[str] = []
    seen: set[str] = set()
    for entry in payload:
        ident: str | None = None
        if isinstance(entry, str):
            ident = entry.strip() or None
        elif isinstance(entry, dict):
            raw = entry.get("number") or entry.get("aci") or entry.get("uuid")
            if isinstance(raw, str):
                ident = raw.strip() or None
        if ident and ident not in seen:
            seen.add(ident)
            accounts.append(ident)
    return accounts


def parse_keyword_csv(value: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Normalize a comma-separated string or sequence into unique lowercase keywords."""
    raw_items = value.split(",") if isinstance(value, str) else list(value)
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = str(item).strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return tuple(result)


@dataclass(frozen=True)
class SignalGroup:
    """Representation of a group returned by GET /v1/groups/{number}."""

    id: str
    internal_id: str
    name: str


@dataclass(frozen=True)
class ManagedChat:
    """Persistent configuration for a Signal group or Note-to-Self list."""

    chat_key: str
    kind: str  # "group" or "note_to_self"
    recipient: str
    signal_name: str
    display_name: str
    group_internal_id: str | None = None
    emoji: str = "📝"
    enabled: bool = True
    item_delimiter: str = ","
    send_add_confirmation: bool = True
    list_keywords: tuple[str, ...] = DEFAULT_GENERIC_LIST_KEYWORDS
    clear_keywords: tuple[str, ...] = DEFAULT_CLEAR_KEYWORDS
    help_keywords: tuple[str, ...] = DEFAULT_HELP_KEYWORDS

    @property
    def list_keywords_set(self) -> frozenset[str]:
        return frozenset(self.list_keywords)

    @property
    def clear_keywords_set(self) -> frozenset[str]:
        return frozenset(self.clear_keywords)

    @property
    def help_keywords_set(self) -> frozenset[str]:
        return frozenset(self.help_keywords)

    @property
    def bot_prefix(self) -> str:
        icon = self.emoji.strip()
        return f"{icon} " if icon else ""

    def to_dict(self, item_count: int | None = None) -> dict[str, Any]:
        """Serialize settings for Web UI JSON responses."""
        data: dict[str, Any] = {
            "chat_key": self.chat_key,
            "kind": self.kind,
            "recipient": self.recipient,
            "group_internal_id": self.group_internal_id,
            "signal_name": self.signal_name,
            "display_name": self.display_name,
            "emoji": self.emoji,
            "enabled": self.enabled,
            "item_delimiter": self.item_delimiter,
            "send_add_confirmation": self.send_add_confirmation,
            "list_keywords": list(self.list_keywords),
            "clear_keywords": list(self.clear_keywords),
            "help_keywords": list(self.help_keywords),
        }
        if item_count is not None:
            data["item_count"] = item_count
        return data


def default_chat_preset(signal_name: str, kind: str = "group") -> dict[str, Any]:
    """Return sensible default icon, item delimiter, and keywords for a chat name."""
    lowered = signal_name.strip().lower()
    if any(token in lowered for token in ("to-do", "todo", "task", "chore")):
        return {
            "display_name": signal_name.strip() or "To-Do List",
            "emoji": "✅",
            "item_delimiter": "-",
            "send_add_confirmation": True,
            "list_keywords": DEFAULT_TODO_LIST_KEYWORDS,
            "clear_keywords": DEFAULT_CLEAR_KEYWORDS,
            "help_keywords": DEFAULT_HELP_KEYWORDS,
        }
    if any(token in lowered for token in ("grocer", "shop", "market", "food")):
        return {
            "display_name": signal_name.strip() or "Grocery List",
            "emoji": "🛒",
            "item_delimiter": ",",
            "send_add_confirmation": True,
            "list_keywords": DEFAULT_GROCERY_LIST_KEYWORDS,
            "clear_keywords": DEFAULT_CLEAR_KEYWORDS,
            "help_keywords": DEFAULT_HELP_KEYWORDS,
        }
    fallback_name = "Note to Self" if kind == "note_to_self" else (signal_name.strip() or "List")
    return {
        "display_name": fallback_name,
        "emoji": "📝",
        "item_delimiter": ",",
        "send_add_confirmation": True,
        "list_keywords": DEFAULT_GENERIC_LIST_KEYWORDS,
        "clear_keywords": DEFAULT_CLEAR_KEYWORDS,
        "help_keywords": DEFAULT_HELP_KEYWORDS,
    }
