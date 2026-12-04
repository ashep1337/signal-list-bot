"""Command parsing and per-chat list formatting."""

from __future__ import annotations

import re

from bot.models import ManagedChat
from bot.store import GroceryStore

_BULLET_RE = re.compile(r"^(?:[*•]+)\s+")
_DASH_SPLIT_RE = re.compile(r"(?:^|\s)-\s+")
_REMOVE_CMD_RE = re.compile(r"^(?:remove|rm|del|delete|got|check)\s+(.+)$", re.IGNORECASE | re.DOTALL)
_DASH_REMOVE_RE = re.compile(r"^-\s+(.+)$")
_ADD_CMD_RE = re.compile(r"^add\s+(.+)$", re.IGNORECASE | re.DOTALL)


def split_items(raw_text: str, item_delimiter: str = ",") -> list[str]:
    """Extract cleaned list items from single-line or multi-line text.

    Lines are always separated on newlines. When item_delimiter is non-empty:
    - '-' splits on leading or whitespace-bounded dashes (e.g. '- Mop',
      '- Mop - Clean microwave') without breaking hyphenated words like 'dry-cleaning'.
    - Any other delimiter (such as ',', ';', '|') splits literally.
    """
    delim = item_delimiter.strip()
    items: list[str] = []
    seen_lower: set[str] = set()

    for line in raw_text.splitlines():
        line_clean = _BULLET_RE.sub("", line.strip())
        if not line_clean:
            continue

        if not delim:
            parts = [line_clean]
        elif delim == "-":
            # Strip leading '- ' or '-Mop' markers and split inline ' - ' markers
            # without breaking hyphenated words like 'check-in' or 'dry-cleaning'.
            if line_clean.startswith("-") and not line_clean.startswith("--"):
                line_clean = line_clean[1:].lstrip()
            parts = _DASH_SPLIT_RE.split(line_clean)
        else:
            parts = line_clean.split(delim)

        for part in parts:
            cleaned = " ".join(part.strip().split())
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key in seen_lower:
                continue
            seen_lower.add(key)
            items.append(cleaned)

    return items


def _parse_remove_selectors(raw_args: str) -> list[str]:
    """Parse item names or 1-based indexes from a remove command."""
    selectors: list[str] = []
    for line in raw_args.splitlines():
        for chunk in line.split(","):
            cleaned = " ".join(chunk.strip().split())
            if not cleaned:
                continue
            tokens = cleaned.split()
            if all(token.isdigit() for token in tokens):
                selectors.extend(tokens)
            else:
                selectors.append(cleaned)
    return selectors


def format_list(store: GroceryStore, chat: ManagedChat) -> str:
    """Format the current list for Signal output using the chat's title & emoji."""
    items = store.list_items(chat.chat_key)
    prefix = chat.bot_prefix
    if not items:
        return f"{prefix}{chat.display_name} is empty."
    lines = [f"{prefix}{chat.display_name} ({len(items)}):"]
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. {item.name}")
    return "\n".join(lines)


def format_help(chat: ManagedChat) -> str:
    """Format concise usage help tailored to a chat's settings."""
    list_kw = ", ".join(sorted(chat.list_keywords_set))
    clear_kw = ", ".join(sorted(chat.clear_keywords_set))
    delim = chat.item_delimiter.strip()
    split_note = (
        f"items separated by new lines or '{delim}'"
        if delim
        else "newline-separated items"
    )
    remove_hint = (
        "remove <item or #> (or: rm, got)"
        if delim.startswith("-")
        else "remove <item or #> (or: rm, got, - <item>)"
    )
    return (
        f"{chat.bot_prefix}{chat.display_name} commands:\n"
        f"• Send any item (or {split_note}) to add it\n"
        f"• Recall list: {list_kw}\n"
        f"• Remove item: {remove_hint}\n"
        f"• Clear list: {clear_kw}\n"
        "• Skip adding a side comment: start with // or #"
    )


def handle_message(
    *,
    text: str,
    chat: ManagedChat,
    sender: str | None,
    store: GroceryStore,
) -> str | None:
    """Process an incoming chat message and return an optional Signal reply."""
    stripped = text.strip()
    if not stripped:
        return None

    prefix = chat.bot_prefix
    # Never react to bot-generated replies or explicit side comments.
    if (prefix and stripped.startswith(prefix)) or stripped.startswith(("//", "#")):
        return None

    lowered = stripped.lower()
    if lowered in chat.list_keywords_set:
        return format_list(store, chat)

    if lowered in chat.clear_keywords_set:
        count = store.clear(chat.chat_key)
        if count == 0:
            return f"{prefix}{chat.display_name} was already empty."
        noun = "item" if count == 1 else "items"
        return f"{prefix}Cleared {count} {noun} from {chat.display_name}."

    if lowered in chat.help_keywords_set:
        return format_help(chat)

    # Single-line "- item" removes an item UNLESS '-' is configured as the add delimiter.
    remove_match = _REMOVE_CMD_RE.match(stripped)
    delim = chat.item_delimiter.strip()
    if not remove_match and "\n" not in stripped and not delim.startswith("-"):
        remove_match = _DASH_REMOVE_RE.match(stripped)

    if remove_match:
        selectors = _parse_remove_selectors(remove_match.group(1))
        if not selectors:
            return None
        removed, not_found = store.remove_items(chat.chat_key, selectors)
        parts: list[str] = []
        if removed:
            parts.append(f"Removed: {', '.join(removed)}")
        if not_found:
            parts.append(f"Not found: {', '.join(not_found)}")
        return f"{prefix}{' | '.join(parts)}"

    add_match = _ADD_CMD_RE.match(stripped)
    raw_items = add_match.group(1) if add_match else stripped
    items = split_items(raw_items, item_delimiter=chat.item_delimiter)
    if not items:
        return None

    added, duplicates = store.add_items(chat.chat_key, items, added_by=sender)
    if not chat.send_add_confirmation:
        return None

    if added and duplicates:
        return f"{prefix}Added: {', '.join(added)} (already on list: {', '.join(duplicates)})"
    if added:
        return f"{prefix}Added: {', '.join(added)}"
    return f"{prefix}Already on list: {', '.join(duplicates)}"
