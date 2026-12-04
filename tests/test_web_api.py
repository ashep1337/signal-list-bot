"""Tests for the Web UI service layer (QR linking, dynamic groups, and list CRUD)."""

import unittest

from bot.app import GroceryBotApp
from bot.config import BotConfig
from bot.models import SignalGroup, parse_accounts_payload
from bot.store import GroceryStore
from bot.web_api import WebApiError, WebService
from tests.test_app import FakeSignalClient


class WebServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.phone = "+15551234567"
        self.grocery_group = SignalGroup(
            id="group.Z3JvY2VyaWVz=",
            internal_id="groceries/int+1==",
            name="Groceries",
        )
        self.todo_group = SignalGroup(
            id="group.dG9kbw==",
            internal_id="todo/int+2==",
            name="To-Do List",
        )
        self.store = GroceryStore(":memory:")

    async def test_unlinked_status_and_qr_proxy(self) -> None:
        client = FakeSignalClient(groups=[], accounts=[])
        app = GroceryBotApp(BotConfig(), self.store, client)
        web = WebService(app)

        status = await web.get_status()
        self.assertTrue(status["signal_api_reachable"])
        self.assertEqual(status["signal_api_mode"], "json-rpc")
        self.assertIsNone(status["active_phone"])
        self.assertEqual(status["accounts"], [])

        png, content_type = await web.get_qr_link("my-vm")
        self.assertEqual(content_type, "image/png")
        self.assertTrue(png.startswith(b"\x89PNG"))

        # Error from signal-api surfaces mode for helpful UI fallback hint
        client.qr_error = RuntimeError("This endpoint is not supported in JSON-RPC mode")
        with self.assertRaises(WebApiError) as ctx:
            await web.get_qr_link("my-vm")
        self.assertEqual(ctx.exception.status, 502)
        self.assertEqual(ctx.exception.extra["signal_api_mode"], "json-rpc")

    async def test_list_chats_merges_presets_and_dynamic_toggles(self) -> None:
        client = FakeSignalClient(
            groups=[self.grocery_group, self.todo_group],
            accounts=[self.phone],
        )
        app = GroceryBotApp(BotConfig(), self.store, client)
        web = WebService(app)

        # Auto-discovers linked account on status poll
        status = await web.get_status()
        self.assertEqual(status["active_phone"], self.phone)

        # Initial groups include smart presets + Note to Self
        listing = await web.list_chats()
        by_name = {c["signal_name"]: c for c in listing["chats"]}
        self.assertEqual(set(by_name.keys()), {"Groceries", "To-Do List", "Note to Self"})
        self.assertEqual(by_name["Groceries"]["emoji"], "🛒")
        self.assertEqual(by_name["Groceries"]["item_delimiter"], ",")
        self.assertEqual(by_name["To-Do List"]["emoji"], "✅")
        self.assertEqual(by_name["To-Do List"]["item_delimiter"], "-")
        self.assertIn("todo", by_name["To-Do List"]["list_keywords"])

        # Enable To-Do List via Web UI (chat_key contains '/' and '+' from Base64!)
        todo_payload = {**by_name["To-Do List"], "enabled": True, "display_name": "House To-Do"}
        saved = web.save_chat(todo_payload)
        self.assertTrue(saved["chat"]["enabled"])
        self.assertEqual(saved["chat"]["display_name"], "House To-Do")
        self.assertEqual(saved["chat"]["item_delimiter"], "-")

        # Add dashed & comma items via Web UI respecting item_delimiter='-'
        chat_key = saved["chat"]["chat_key"]
        added = web.add_items(chat_key, "- Call plumber, check kitchen sink\n- Mop")
        self.assertEqual(added["added"], ["Call plumber, check kitchen sink", "Mop"])
        self.assertEqual(len(added["items"]), 2)

        # Push list directly to Signal from Web UI
        pushed = await web.send_list(chat_key)
        self.assertEqual(
            pushed["message"],
            "✅ House To-Do (2):\n1. Call plumber, check kitchen sink\n2. Mop",
        )
        self.assertEqual(
            client.sent,
            [(self.phone, self.todo_group.id, "✅ House To-Do (2):\n1. Call plumber, check kitchen sink\n2. Mop")],
        )

        # Delete items by ID & clear
        for item in added["items"]:
            after_delete = web.delete_item(chat_key, item["id"])
        self.assertEqual(after_delete["items"], [])

        web.add_items(chat_key, "Task A\nTask B")
        cleared = web.clear_items(chat_key)
        self.assertEqual(cleared["cleared"], 2)
        self.assertEqual(cleared["items"], [])

    async def test_select_account_validation(self) -> None:
        client = FakeSignalClient(accounts=[self.phone])
        app = GroceryBotApp(BotConfig(), self.store, client)
        web = WebService(app)

        with self.assertRaises(WebApiError) as ctx:
            await web.select_account("not-a-number")
        self.assertEqual(ctx.exception.status, 400)

        res = await web.select_account(self.phone)
        self.assertEqual(res["active_phone"], self.phone)
        self.assertEqual(app.get_active_phone(), self.phone)

    async def test_parse_accounts_dict_format_and_self_heal_corrupted_setting(self) -> None:
        parsed = parse_accounts_payload(
            [
                {"number": "+15551234567", "aci": "edf7cf19-64dd-4848-a20c-34c1c922eb9f"},
                {"aci": "11111111-2222-3333-4444-555555555555"},
                "+15550009999",
            ]
        )
        self.assertEqual(
            parsed,
            ["+15551234567", "11111111-2222-3333-4444-555555555555", "+15550009999"],
        )

        # Simulate corrupted stringified dict previously stored in SQLite
        self.store.set_setting(
            "phone_number",
            "{'number': '+15551234567', 'aci': 'edf7cf19-64dd-4848-a20c-34c1c922eb9f'}",
        )
        client = FakeSignalClient(groups=[self.grocery_group], accounts=[self.phone])
        app = GroceryBotApp(BotConfig(), self.store, client)
        web = WebService(app)

        status = await web.get_status()
        self.assertEqual(status["active_phone"], self.phone)
        self.assertEqual(self.store.get_setting("phone_number"), self.phone)


if __name__ == "__main__":
    unittest.main()
