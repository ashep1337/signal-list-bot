"""Async HTTP and WebSocket client for bbernhard/signal-cli-rest-api."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
import json
import logging
from typing import Any
from urllib.parse import urlencode

import aiohttp
import websockets

from bot.models import SignalGroup, parse_accounts_payload

logger = logging.getLogger(__name__)


class SignalApiError(RuntimeError):
    """Raised when signal-cli-rest-api returns an HTTP error payload."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"Signal API error ({status}): {detail}")
        self.status = status
        self.detail = detail


class SignalRestClient:
    """Thin client for signal-cli-rest-api in json-rpc mode."""

    def __init__(self, api_url: str) -> None:
        self.api_url = api_url.rstrip("/")
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> SignalRestClient:
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    def ws_receive_url(self, phone_number: str) -> str:
        """Build WebSocket URL for /v1/receive/{phone_number}."""
        if self.api_url.startswith("https://"):
            base = "wss://" + self.api_url.removeprefix("https://")
        else:
            base = "ws://" + self.api_url.removeprefix("http://")
        return f"{base}/v1/receive/{phone_number}"

    def _require_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("SignalRestClient must be used inside 'async with'.")
        return self._session

    async def get_about(self) -> dict[str, Any]:
        """Fetch API version and execution mode from GET /v1/about."""
        session = self._require_session()
        async with session.get(f"{self.api_url}/v1/about") as resp:
            if resp.status >= 400:
                raise SignalApiError(resp.status, await resp.text())
            data = await resp.json()
            return data if isinstance(data, dict) else {}

    async def get_accounts(self) -> list[str]:
        """Fetch linked/registered account phone numbers from GET /v1/accounts."""
        session = self._require_session()
        async with session.get(f"{self.api_url}/v1/accounts") as resp:
            if resp.status >= 400:
                raise SignalApiError(resp.status, await resp.text())
            data = await resp.json()
        return parse_accounts_payload(data)

    async def get_qr_link(self, device_name: str) -> tuple[bytes, str]:
        """Fetch the linking QR code PNG from GET /v1/qrcodelink."""
        session = self._require_session()
        query = urlencode({"device_name": device_name or "signal-lists"})
        url = f"{self.api_url}/v1/qrcodelink?{query}"
        async with session.get(url) as resp:
            body = await resp.read()
            content_type = resp.headers.get("Content-Type", "application/octet-stream")
            if resp.status >= 400 or not content_type.startswith("image/"):
                detail = body.decode("utf-8", errors="replace").strip()
                try:
                    parsed = json.loads(detail)
                    if isinstance(parsed, dict) and parsed.get("error"):
                        detail = str(parsed["error"]).strip()
                except json.JSONDecodeError:
                    pass
                raise SignalApiError(resp.status if resp.status >= 400 else 502, detail or "QR link unavailable")
            return body, content_type

    async def get_groups(self, phone_number: str) -> list[SignalGroup]:
        """Fetch all Signal groups visible to the linked account."""
        session = self._require_session()
        url = f"{self.api_url}/v1/groups/{phone_number}"
        async with session.get(url) as resp:
            if resp.status >= 400:
                raise SignalApiError(resp.status, await resp.text())
            payload = await resp.json()

        groups: list[SignalGroup] = []
        if not isinstance(payload, list):
            return groups
        for entry in payload:
            group_id = entry.get("id")
            internal_id = entry.get("internal_id")
            name = entry.get("name", "")
            if group_id and internal_id:
                groups.append(SignalGroup(id=group_id, internal_id=internal_id, name=name))
        return groups

    async def send_message(self, phone_number: str, recipient: str, message: str) -> str | None:
        """Send a Signal text message via POST /v2/send and return its timestamp."""
        session = self._require_session()
        url = f"{self.api_url}/v2/send"
        body = {
            "number": phone_number,
            "recipients": [recipient],
            "message": message,
        }
        async with session.post(url, json=body) as resp:
            if resp.status >= 400:
                detail = await resp.text()
                raise SignalApiError(resp.status, detail)
            data = await resp.json()
        timestamp = data.get("timestamp")
        return str(timestamp) if timestamp is not None else None

    async def iter_envelopes(
        self,
        phone_number: str,
        on_state: Callable[[str, str | None], None] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream incoming WebSocket message payloads with exponential backoff."""
        backoff = 1.0
        max_backoff = 30.0
        ws_url = self.ws_receive_url(phone_number)

        while True:
            try:
                if on_state:
                    on_state("connecting", None)
                logger.info("Connecting to Signal WebSocket at %s", ws_url)
                async with websockets.connect(
                    ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    if on_state:
                        on_state("connected", None)
                    logger.info("Connected to Signal WebSocket.")
                    backoff = 1.0
                    async for raw in ws:
                        if not raw:
                            continue
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            logger.warning("Skipping non-JSON WebSocket payload: %r", raw)
                            continue
                        if isinstance(data, dict):
                            yield data
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_text = str(exc)
                if on_state:
                    on_state("error", err_text)
                logger.warning(
                    "Signal WebSocket disconnected (%s); reconnecting in %.1fs...",
                    err_text,
                    backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, max_backoff)
