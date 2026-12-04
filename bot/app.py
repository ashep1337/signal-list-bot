"""Bot runtime loop, envelope parsing, dynamic account discovery, and loop prevention."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
import logging
from typing import Any, Protocol

from bot.commands import format_list, handle_message
from bot.config import BotConfig, E164_RE
from bot.models import ManagedChat, SignalGroup, default_chat_preset
from bot.store import GroceryStore

logger = logging.getLogger(__name__)


class SignalClientProtocol(Protocol):
    """Minimal Signal client interface for dependency injection and testing."""

    async def get_about(self) -> dict[str, Any]: ...
    async def get_accounts(self) -> list[str]: ...
    async def get_qr_link(self, device_name: str) -> tuple[bytes, str]: ...
    async def get_groups(self, phone_number: str) -> list[SignalGroup]: ...
    async def send_message(self, phone_number: str, recipient: str, message: str) -> str | None: ...

    def iter_envelopes(
        self,
        phone_number: str,
        on_state: Callable[[str, str | None], None] | None = None,
    ) -> AsyncIterator[dict[str, Any]]: ...


@dataclass(frozen=True)
class IncomingMessage:
    """Normalized incoming message extracted from a Signal envelope."""

    kind: str  # "group" or "note_to_self"
    text: str
    sender: str | None
    timestamp: str | None
    group_internal_id: str | None = None

    def chat_key(self, own_number: str) -> str | None:
        if self.kind == "group" and self.group_internal_id:
            return f"group:{self.group_internal_id}"
        if self.kind == "note_to_self":
            return f"self:{own_number}"
        return None


def extract_incoming_message(
    payload: dict[str, Any],
    own_number: str,
) -> IncomingMessage | None:
    """Extract text and routing metadata from dataMessage or syncMessage envelopes."""
    account = payload.get("account")
    if account and account != own_number:
        return None

    envelope = payload.get("envelope")
    if not isinstance(envelope, dict):
        return None

    data_msg = envelope.get("dataMessage")
    if isinstance(data_msg, dict):
        text = data_msg.get("message")
        if not isinstance(text, str) or not text.strip():
            return None
        group_info = data_msg.get("groupInfo") or {}
        group_internal_id = group_info.get("groupId")
        if not group_internal_id:
            # Ignore 1-on-1 DMs from external contacts so casual chats never hit a list.
            return None
        sender = envelope.get("sourceNumber") or envelope.get("source") or envelope.get("sourceName")
        raw_ts = data_msg.get("timestamp") or envelope.get("timestamp")
        return IncomingMessage(
            kind="group",
            text=text,
            sender=sender,
            timestamp=str(raw_ts) if raw_ts is not None else None,
            group_internal_id=group_internal_id,
        )

    sync_msg = envelope.get("syncMessage")
    if isinstance(sync_msg, dict):
        sent_msg = sync_msg.get("sentMessage")
        if not isinstance(sent_msg, dict):
            return None
        text = sent_msg.get("message")
        if not isinstance(text, str) or not text.strip():
            return None
        sender = envelope.get("sourceNumber") or envelope.get("source") or own_number
        raw_ts = sent_msg.get("timestamp") or envelope.get("timestamp")
        ts = str(raw_ts) if raw_ts is not None else None

        group_info = sent_msg.get("groupInfo") or {}
        group_internal_id = group_info.get("groupId")
        if group_internal_id:
            return IncomingMessage(
                kind="group",
                text=text,
                sender=sender,
                timestamp=ts,
                group_internal_id=group_internal_id,
            )

        dest = sent_msg.get("destinationNumber") or sent_msg.get("destination")
        dest_uuid = sent_msg.get("destinationUuid")
        source_uuid = envelope.get("sourceUuid")
        is_note_to_self = dest == own_number or (
            dest is None and bool(source_uuid) and dest_uuid == source_uuid
        )
        if is_note_to_self:
            return IncomingMessage(
                kind="note_to_self",
                text=text,
                sender=sender,
                timestamp=ts,
            )

    return None


class GroceryBotApp:
    """Stateful Signal list coordinator shared by the WebSocket worker and Web UI."""

    def __init__(
        self,
        config: BotConfig,
        store: GroceryStore,
        client: SignalClientProtocol,
    ) -> None:
        self.config = config
        self.store = store
        self.client = client
        self.ws_status: str = "unlinked"
        self.last_error: str | None = None
        self._sent_timestamps: deque[str] = deque(maxlen=200)
        self._recent_sent_replies: deque[tuple[str, str]] = deque(maxlen=100)
        self._account_changed = asyncio.Event()
        self._seeded_from_env = False

        if self.config.phone_number and not self.store.get_setting("phone_number"):
            self.store.set_setting("phone_number", self.config.phone_number)

    def _set_ws_state(self, status: str, error: str | None) -> None:
        self.ws_status = status
        self.last_error = error

    def get_active_phone(self) -> str | None:
        stored = self.store.get_setting("phone_number")
        if stored:
            # Self-heal any previously corrupted value (e.g., stringified dict from older build).
            if E164_RE.match(stored) or (len(stored) == 36 and stored.count("-") == 4):
                return stored
            logger.warning("Clearing invalid stored account identifier %r", stored)
            self.store.delete_setting("phone_number")
        return self.config.phone_number

    def set_active_phone(self, phone_number: str) -> None:
        """Persist selected linked phone number and trigger listener reconnect."""
        self.store.set_setting("phone_number", phone_number)
        self.last_error = None
        self._account_changed.set()

    async def discover_and_activate_account(self) -> str | None:
        """Check signal-api for linked accounts and auto-activate the first if unset."""
        try:
            accounts = await self.client.get_accounts()
        except Exception as exc:
            self._set_ws_state("error", str(exc))
            return None

        if not accounts:
            self._set_ws_state("unlinked", None)
            return None

        current = self.get_active_phone()
        if current and current in accounts:
            return current

        selected = accounts[0]
        logger.info("Auto-selected linked Signal account %s", selected)
        self.store.set_setting("phone_number", selected)
        return selected

    async def seed_from_env_if_empty(self, phone_number: str) -> None:
        """Seed managed chats once from legacy .env settings when DB has none."""
        if self._seeded_from_env:
            return
        self._seeded_from_env = True

        if self.store.list_managed_chats():
            return

        if self.config.allow_note_to_self:
            preset = default_chat_preset("Note to Self", kind="note_to_self")
            self.store.upsert_managed_chat(
                ManagedChat(
                    chat_key=f"self:{phone_number}",
                    kind="note_to_self",
                    recipient=phone_number,
                    signal_name="Note to Self",
                    display_name=preset["display_name"],
                    emoji=preset["emoji"],
                    enabled=True,
                    item_delimiter=self.config.item_delimiter,
                    send_add_confirmation=self.config.send_add_confirmation,
                    list_keywords=self.config.list_keywords,
                    clear_keywords=self.config.clear_keywords,
                    help_keywords=self.config.help_keywords,
                )
            )

        if not self.config.group_name and not self.config.group_id:
            return

        try:
            groups = await self.client.get_groups(phone_number)
        except Exception as exc:
            logger.warning("Could not load groups for initial .env seed (%s).", exc)
            self._seeded_from_env = False
            return

        for group in groups:
            matches_id = bool(
                self.config.group_id
                and (group.id == self.config.group_id or group.internal_id == self.config.group_id)
            )
            matches_name = bool(
                self.config.group_name
                and group.name.strip().casefold() == self.config.group_name.strip().casefold()
            )
            if not (matches_id or matches_name):
                continue

            preset = default_chat_preset(group.name, kind="group")
            self.store.upsert_managed_chat(
                ManagedChat(
                    chat_key=f"group:{group.internal_id}",
                    kind="group",
                    recipient=group.id,
                    group_internal_id=group.internal_id,
                    signal_name=group.name,
                    display_name=preset["display_name"],
                    emoji=preset["emoji"],
                    enabled=True,
                    item_delimiter=self.config.item_delimiter,
                    send_add_confirmation=self.config.send_add_confirmation,
                    list_keywords=self.config.list_keywords,
                    clear_keywords=self.config.clear_keywords,
                    help_keywords=self.config.help_keywords,
                )
            )
            logger.info("Seeded enabled group %r from environment config.", group.name)

    async def send_reply(self, phone_number: str, chat: ManagedChat, text: str) -> str | None:
        """Send a Signal reply with race-safe echo loop protection."""
        signature = (chat.chat_key, text.strip())
        self._recent_sent_replies.append(signature)
        sent_ts = await self.client.send_message(phone_number, chat.recipient, text)
        if sent_ts:
            self._sent_timestamps.append(sent_ts)
        return sent_ts

    async def send_list_to_signal(self, chat_key: str) -> str:
        """Push the current formatted list for a managed chat to Signal."""
        phone = self.get_active_phone()
        if not phone:
            raise ValueError("No Signal account is linked yet.")
        chat = self.store.get_managed_chat(chat_key)
        if chat is None:
            raise KeyError(f"Unknown managed chat: {chat_key}")
        body = format_list(self.store, chat)
        await self.send_reply(phone, chat, body)
        return body

    async def process_payload(self, payload: dict[str, Any]) -> None:
        """Handle a single WebSocket event payload against live SQLite chat settings."""
        phone = self.get_active_phone()
        if not phone:
            return

        msg = extract_incoming_message(payload, phone)
        if msg is None:
            return

        if msg.timestamp and msg.timestamp in self._sent_timestamps:
            return

        chat_key = msg.chat_key(phone)
        if not chat_key:
            return

        # Drop echoed bot replies even if the syncMessage beats /v2/send's HTTP response.
        if (chat_key, msg.text.strip()) in self._recent_sent_replies:
            return

        chat = self.store.get_managed_chat(chat_key)
        if chat is None or not chat.enabled:
            return

        reply = handle_message(
            text=msg.text,
            chat=chat,
            sender=msg.sender,
            store=self.store,
        )
        if reply is None:
            return

        await self.send_reply(phone, chat, reply)

    async def _stream_for_account(self, phone_number: str) -> None:
        async for payload in self.client.iter_envelopes(phone_number, on_state=self._set_ws_state):
            try:
                await self.process_payload(payload)
            except Exception:
                logger.exception("Error processing Signal message payload.")

    async def run_listener(self) -> None:
        """Supervise account discovery and the WebSocket listener until cancelled."""
        while True:
            self._account_changed.clear()
            phone = await self.discover_and_activate_account()
            if not phone:
                try:
                    await asyncio.wait_for(self._account_changed.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    pass
                continue

            await self.seed_from_env_if_empty(phone)

            stream_task = asyncio.create_task(self._stream_for_account(phone))
            change_task = asyncio.create_task(self._account_changed.wait())
            try:
                done, pending = await asyncio.wait(
                    {stream_task, change_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if task is stream_task and not task.cancelled():
                        exc = task.exception()
                        if exc is not None:
                            logger.warning("Listener exited unexpectedly (%s); retrying.", exc)
            except asyncio.CancelledError:
                stream_task.cancel()
                change_task.cancel()
                await asyncio.gather(stream_task, change_task, return_exceptions=True)
                raise


async def run_service(config: BotConfig) -> None:
    """Run the Signal bot listener and built-in Web UI concurrently."""
    from bot.signal_client import SignalRestClient
    from bot.web import start_web_server

    store = GroceryStore(config.db_path)
    async with SignalRestClient(config.signal_api_url) as client:
        app = GroceryBotApp(config=config, store=store, client=client)
        runner = await start_web_server(app)
        listener_task = asyncio.create_task(app.run_listener())
        try:
            await listener_task
        finally:
            listener_task.cancel()
            await asyncio.gather(listener_task, return_exceptions=True)
            await runner.cleanup()
