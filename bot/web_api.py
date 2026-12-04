"""Framework-independent Web API logic shared by aiohttp routes and unit tests."""

from __future__ import annotations

from typing import Any

from bot.app import GroceryBotApp
from bot.commands import split_items
from bot.config import E164_RE
from bot.models import (
    DEFAULT_CLEAR_KEYWORDS,
    DEFAULT_GENERIC_LIST_KEYWORDS,
    DEFAULT_HELP_KEYWORDS,
    ManagedChat,
    default_chat_preset,
    parse_keyword_csv,
)


class WebApiError(Exception):
    """Structured HTTP-friendly error raised by WebService methods."""

    def __init__(self, status: int, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra or {}


class WebService:
    """Coordinates Web UI requests against GroceryBotApp, SQLite, and Signal API."""

    def __init__(self, app: GroceryBotApp) -> None:
        self.app = app

    async def get_status(self) -> dict[str, Any]:
        """Return Signal API reachability, linked accounts, and WebSocket state."""
        about: dict[str, Any] = {}
        accounts: list[str] = []
        reachable = True
        api_error: str | None = None

        try:
            about = await self.app.client.get_about()
            accounts = await self.app.client.get_accounts()
        except Exception as exc:
            reachable = False
            api_error = str(exc)

        active_phone = self.app.get_active_phone()
        if reachable and accounts and (not active_phone or active_phone not in accounts):
            active_phone = await self.app.discover_and_activate_account()

        return {
            "signal_api_reachable": reachable,
            "signal_api_mode": about.get("mode"),
            "signal_api_version": about.get("version"),
            "signal_api_error": api_error,
            "accounts": accounts,
            "active_phone": active_phone,
            "ws_status": self.app.ws_status,
            "last_error": self.app.last_error,
            "device_name": self.app.config.device_name,
        }

    async def get_qr_link(self, device_name: str | None = None) -> tuple[bytes, str]:
        """Proxy QR PNG bytes from signal-cli-rest-api."""
        name = (device_name or self.app.config.device_name).strip() or "signal-lists"
        try:
            return await self.app.client.get_qr_link(name)
        except Exception as exc:
            mode: str | None = None
            try:
                about = await self.app.client.get_about()
                mode = about.get("mode")
            except Exception:
                pass
            raise WebApiError(
                502,
                str(exc),
                extra={"signal_api_mode": mode},
            ) from exc

    async def select_account(self, phone_number: str) -> dict[str, Any]:
        """Set the active linked Signal phone number (or ACI UUID) and reconnect the listener."""
        cleaned = phone_number.strip()
        is_uuid = len(cleaned) == 36 and cleaned.count("-") == 4
        if not (E164_RE.match(cleaned) or is_uuid):
            raise WebApiError(
                400,
                "Account identifier must be an E.164 phone number (e.g. +15551234567) or an ACI UUID.",
            )
        self.app.set_active_phone(cleaned)
        return {"active_phone": cleaned}

    async def list_chats(self) -> dict[str, Any]:
        """Return all Signal groups + Note to Self merged with SQLite settings and item counts."""
        phone = self.app.get_active_phone()
        if not phone:
            return {"active_phone": None, "chats": [], "warning": None}

        saved_by_key = {chat.chat_key: chat for chat in self.app.store.list_managed_chats()}
        counts = self.app.store.item_counts_by_chat()
        warning: str | None = None

        live_groups = []
        try:
            live_groups = await self.app.client.get_groups(phone)
        except Exception as exc:
            warning = f"Could not refresh Signal groups: {exc}"

        entries: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        # 1. Live Signal groups from signal-api
        for group in live_groups:
            chat_key = f"group:{group.internal_id}"
            seen_keys.add(chat_key)
            existing = saved_by_key.get(chat_key)
            if existing is not None:
                # Keep recipient and signal_name synced if Signal updated them.
                if existing.recipient != group.id or existing.signal_name != group.name:
                    existing = ManagedChat(
                        chat_key=existing.chat_key,
                        kind=existing.kind,
                        recipient=group.id,
                        group_internal_id=group.internal_id,
                        signal_name=group.name,
                        display_name=existing.display_name,
                        emoji=existing.emoji,
                        enabled=existing.enabled,
                        item_delimiter=existing.item_delimiter,
                        send_add_confirmation=existing.send_add_confirmation,
                        list_keywords=existing.list_keywords,
                        clear_keywords=existing.clear_keywords,
                        help_keywords=existing.help_keywords,
                    )
                    self.app.store.upsert_managed_chat(existing)
                entry = existing.to_dict(item_count=counts.get(chat_key, 0))
            else:
                preset = default_chat_preset(group.name, kind="group")
                entry = ManagedChat(
                    chat_key=chat_key,
                    kind="group",
                    recipient=group.id,
                    group_internal_id=group.internal_id,
                    signal_name=group.name,
                    display_name=preset["display_name"],
                    emoji=preset["emoji"],
                    enabled=False,
                    item_delimiter=preset["item_delimiter"],
                    send_add_confirmation=preset["send_add_confirmation"],
                    list_keywords=preset["list_keywords"],
                    clear_keywords=preset["clear_keywords"],
                    help_keywords=preset["help_keywords"],
                ).to_dict(item_count=counts.get(chat_key, 0))
            entry["live"] = True
            entries.append(entry)

        # 2. Virtual Note to Self chat
        self_key = f"self:{phone}"
        seen_keys.add(self_key)
        existing_self = saved_by_key.get(self_key)
        if existing_self is not None:
            self_entry = existing_self.to_dict(item_count=counts.get(self_key, 0))
        else:
            preset = default_chat_preset("Note to Self", kind="note_to_self")
            self_entry = ManagedChat(
                chat_key=self_key,
                kind="note_to_self",
                recipient=phone,
                signal_name="Note to Self",
                display_name=preset["display_name"],
                emoji=preset["emoji"],
                enabled=False,
                item_delimiter=preset["item_delimiter"],
                send_add_confirmation=preset["send_add_confirmation"],
                list_keywords=preset["list_keywords"],
                clear_keywords=preset["clear_keywords"],
                help_keywords=preset["help_keywords"],
            ).to_dict(item_count=counts.get(self_key, 0))
        self_entry["live"] = True
        entries.append(self_entry)

        # 3. Any previously saved groups that weren't in the live list (e.g., offline API)
        for chat_key, saved in saved_by_key.items():
            if chat_key in seen_keys:
                continue
            entry = saved.to_dict(item_count=counts.get(chat_key, 0))
            entry["live"] = False
            entries.append(entry)

        entries.sort(
            key=lambda item: (
                not item["enabled"],
                item["kind"] == "note_to_self",
                item["display_name"].casefold(),
            )
        )
        return {"active_phone": phone, "chats": entries, "warning": warning}

    def save_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Enable, disable, or customize a Signal chat's list settings."""
        chat_key = str(payload.get("chat_key", "")).strip()
        if not chat_key:
            raise WebApiError(400, "chat_key is required.")

        existing = self.app.store.get_managed_chat(chat_key)
        kind = str(payload.get("kind") or (existing.kind if existing else "")).strip()
        recipient = str(payload.get("recipient") or (existing.recipient if existing else "")).strip()
        signal_name = str(payload.get("signal_name") or (existing.signal_name if existing else "")).strip()

        if kind not in {"group", "note_to_self"}:
            raise WebApiError(400, "kind must be 'group' or 'note_to_self'.")
        if not recipient:
            raise WebApiError(400, "recipient is required.")

        group_internal_id = payload.get("group_internal_id")
        if group_internal_id is None and existing is not None:
            group_internal_id = existing.group_internal_id
        if kind == "group" and not group_internal_id and chat_key.startswith("group:"):
            group_internal_id = chat_key.removeprefix("group:")

        preset = default_chat_preset(signal_name or "List", kind=kind)
        display_name = str(
            payload.get("display_name")
            if payload.get("display_name") is not None
            else (existing.display_name if existing else preset["display_name"])
        ).strip()
        if not display_name:
            display_name = signal_name or preset["display_name"]

        emoji = str(
            payload.get("emoji")
            if payload.get("emoji") is not None
            else (existing.emoji if existing else preset["emoji"])
        ).strip()

        enabled = bool(payload["enabled"]) if "enabled" in payload else (existing.enabled if existing else True)
        if "item_delimiter" in payload and payload["item_delimiter"] is not None:
            item_delimiter = str(payload["item_delimiter"]).strip()
        elif "split_commas" in payload:
            item_delimiter = "," if bool(payload["split_commas"]) else ""
        else:
            item_delimiter = existing.item_delimiter if existing else preset["item_delimiter"]
        send_add_confirmation = (
            bool(payload["send_add_confirmation"])
            if "send_add_confirmation" in payload
            else (existing.send_add_confirmation if existing else preset["send_add_confirmation"])
        )

        list_keywords = (
            parse_keyword_csv(payload["list_keywords"])
            if "list_keywords" in payload
            else (existing.list_keywords if existing else preset["list_keywords"])
        ) or DEFAULT_GENERIC_LIST_KEYWORDS
        clear_keywords = (
            parse_keyword_csv(payload["clear_keywords"])
            if "clear_keywords" in payload
            else (existing.clear_keywords if existing else preset["clear_keywords"])
        ) or DEFAULT_CLEAR_KEYWORDS
        help_keywords = (
            parse_keyword_csv(payload["help_keywords"])
            if "help_keywords" in payload
            else (existing.help_keywords if existing else preset["help_keywords"])
        ) or DEFAULT_HELP_KEYWORDS

        chat = ManagedChat(
            chat_key=chat_key,
            kind=kind,
            recipient=recipient,
            group_internal_id=str(group_internal_id) if group_internal_id else None,
            signal_name=signal_name or display_name,
            display_name=display_name,
            emoji=emoji,
            enabled=enabled,
            item_delimiter=item_delimiter,
            send_add_confirmation=send_add_confirmation,
            list_keywords=list_keywords,
            clear_keywords=clear_keywords,
            help_keywords=help_keywords,
        )
        self.app.store.upsert_managed_chat(chat)
        counts = self.app.store.item_counts_by_chat()
        return {"chat": chat.to_dict(item_count=counts.get(chat_key, 0))}

    def get_items(self, chat_key: str) -> dict[str, Any]:
        cleaned = chat_key.strip()
        if not cleaned:
            raise WebApiError(400, "chat_key is required.")
        items = [item.to_dict() for item in self.app.store.list_items(cleaned)]
        return {"chat_key": cleaned, "items": items}

    def add_items(self, chat_key: str, text: str) -> dict[str, Any]:
        cleaned_key = chat_key.strip()
        if not cleaned_key:
            raise WebApiError(400, "chat_key is required.")
        chat = self.app.store.get_managed_chat(cleaned_key)
        item_delimiter = chat.item_delimiter if chat is not None else ","
        parsed = split_items(text, item_delimiter=item_delimiter)
        if not parsed:
            raise WebApiError(400, "Enter at least one item.")
        added, duplicates = self.app.store.add_items(cleaned_key, parsed, added_by="web-ui")
        items = [item.to_dict() for item in self.app.store.list_items(cleaned_key)]
        return {
            "chat_key": cleaned_key,
            "added": added,
            "duplicates": duplicates,
            "items": items,
        }

    def delete_item(self, chat_key: str, item_id: int) -> dict[str, Any]:
        cleaned_key = chat_key.strip()
        if not cleaned_key:
            raise WebApiError(400, "chat_key is required.")
        removed = self.app.store.remove_item_by_id(cleaned_key, item_id)
        if not removed:
            raise WebApiError(404, "Item not found.")
        items = [item.to_dict() for item in self.app.store.list_items(cleaned_key)]
        return {"chat_key": cleaned_key, "items": items}

    def clear_items(self, chat_key: str) -> dict[str, Any]:
        cleaned_key = chat_key.strip()
        if not cleaned_key:
            raise WebApiError(400, "chat_key is required.")
        cleared = self.app.store.clear(cleaned_key)
        return {"chat_key": cleaned_key, "cleared": cleared, "items": []}

    async def send_list(self, chat_key: str) -> dict[str, Any]:
        cleaned_key = chat_key.strip()
        if not cleaned_key:
            raise WebApiError(400, "chat_key is required.")
        try:
            body = await self.app.send_list_to_signal(cleaned_key)
        except KeyError as exc:
            raise WebApiError(404, "Enable this group before sending to Signal.") from exc
        except ValueError as exc:
            raise WebApiError(400, str(exc)) from exc
        except Exception as exc:
            raise WebApiError(502, f"Failed to send list to Signal: {exc}") from exc
        return {"chat_key": cleaned_key, "message": body}
