"""aiohttp web server exposing the Signal Lists dashboard and JSON API."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiohttp import web

from bot.app import GroceryBotApp
from bot.web_api import WebApiError, WebService

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


def _error_response(err: WebApiError) -> web.Response:
    body: dict[str, Any] = {"error": err.message}
    body.update(err.extra)
    return web.json_response(body, status=err.status)


async def _read_json(request: web.Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception as exc:
        raise WebApiError(400, "Request body must be valid JSON.") from exc
    if not isinstance(data, dict):
        raise WebApiError(400, "Request body must be a JSON object.")
    return data


def create_web_app(bot_app: GroceryBotApp) -> web.Application:
    """Create the aiohttp Application wired to the live bot runtime."""
    service = WebService(bot_app)
    app = web.Application()

    async def index(_: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def status(_: web.Request) -> web.Response:
        return web.json_response(await service.get_status())

    async def qr_link(request: web.Request) -> web.Response:
        device_name = request.query.get("device_name")
        try:
            png_bytes, content_type = await service.get_qr_link(device_name)
        except WebApiError as err:
            return _error_response(err)
        return web.Response(
            body=png_bytes,
            content_type=content_type.split(";")[0],
            headers={"Cache-Control": "no-store"},
        )

    async def set_account(request: web.Request) -> web.Response:
        try:
            data = await _read_json(request)
            result = await service.select_account(str(data.get("phone_number", "")))
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def list_chats(_: web.Request) -> web.Response:
        return web.json_response(await service.list_chats())

    async def save_chat(request: web.Request) -> web.Response:
        try:
            data = await _read_json(request)
            result = service.save_chat(data)
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def get_items(request: web.Request) -> web.Response:
        try:
            result = service.get_items(request.query.get("chat_key", ""))
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def add_items(request: web.Request) -> web.Response:
        try:
            data = await _read_json(request)
            result = service.add_items(
                str(data.get("chat_key", "")),
                str(data.get("text", "")),
            )
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def delete_item(request: web.Request) -> web.Response:
        try:
            item_id = int(request.match_info["item_id"])
            result = service.delete_item(request.query.get("chat_key", ""), item_id)
        except ValueError:
            return web.json_response({"error": "Invalid item ID."}, status=400)
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def clear_items(request: web.Request) -> web.Response:
        try:
            data = await _read_json(request)
            result = service.clear_items(str(data.get("chat_key", "")))
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    async def send_list(request: web.Request) -> web.Response:
        try:
            data = await _read_json(request)
            result = await service.send_list(str(data.get("chat_key", "")))
        except WebApiError as err:
            return _error_response(err)
        return web.json_response(result)

    app.router.add_get("/", index)
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/qr", qr_link)
    app.router.add_post("/api/account", set_account)
    app.router.add_get("/api/chats", list_chats)
    app.router.add_put("/api/chats", save_chat)
    app.router.add_get("/api/items", get_items)
    app.router.add_post("/api/items", add_items)
    app.router.add_delete("/api/items/{item_id}", delete_item)
    app.router.add_post("/api/items/clear", clear_items)
    app.router.add_post("/api/items/send", send_list)
    return app


async def start_web_server(bot_app: GroceryBotApp) -> web.AppRunner:
    """Start the aiohttp web server on the configured host and port."""
    app = create_web_app(bot_app)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, bot_app.config.web_host, bot_app.config.web_port)
    await site.start()
    logger.info(
        "Web UI listening on http://%s:%d",
        bot_app.config.web_host,
        bot_app.config.web_port,
    )
    return runner
