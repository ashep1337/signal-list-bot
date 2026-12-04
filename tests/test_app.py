"""Tests for Signal envelope parsing, dynamic multi-group routing, and loop prevention."""

import os
import unittest
from unittest.mock import patch

from bot.app import GroceryBotApp, extract_incoming_message
from bot.config import BotConfig
from bot.models import ManagedChat, SignalGroup, default_chat_preset
from bot.store import GroceryStore


class FakeSignalClient:
    """In-memory Signal REST client mock."""

    def __init__(
        self,
        groups: list[SignalGroup] | None = None,
        accounts: list[str] | None = None,
        mode: str = "json-rpc",
    ) -> None:
        self.groups = groups or []
        self.accounts = accounts if accounts is not None else []
        self.mode = mode
        self.qr_bytes = b"\x89PNG\r\n\x1a\nfake-qr"
        self.qr_error: Exception | None = None
        self.sent: list[tuple[str, str, str]] = []
        self._ts_counter = 9000000

    async def get_about(self) -> dict[str, str]:
        return {"mode": self.mode, "version": "0.102"}

    async def get_accounts(self) -> list[str]:
        return list(self.accounts)

    async def get_qr_link(self, device_name: str) -> tuple[bytes, str]:
        if self.qr_error is not None:
            raise self.qr_error
        return self.qr_bytes, "image/png"

    async def get_groups(self, phone_number: str) -> list[SignalGroup]:
        return list(self.groups)

    async def send_message(self, phone_number: str, recipient: str, message: str) -> str:
        self.sent.append((phone_number, recipient, message))
        self._ts_counter += 1
        return str(self._ts_counter)

    async def iter_envelopes(self, phone_number: str, on_state=None):
        if False:
            yield {}


class ConfigValidationTests(unittest.TestCase):
    def test_empty_env_is_valid_for_web_ui_setup(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            cfg = BotConfig.from_env()
            self.assertIsNone(cfg.phone_number)
            self.assertEqual(cfg.web_port, 8090)

    def test_rejects_malformed_phone_number(self) -> None:
        with patch.dict(os.environ, {"SIGNAL_PHONE_NUMBER": "5551234567"}, clear=True):
            with self.assertRaises(ValueError):
                BotConfig.from_env()


class MultiGroupBotFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.own_number = "+15551234567"
        self.grocery_group = SignalGroup(
            id="group.Z3JvY2VyaWVz=",
            internal_id="groceries_int==",
            name="Groceries",
        )
        self.todo_group = SignalGroup(
            id="group.dG9kbw==",
            internal_id="todo_int==",
            name="To-Do List",
        )
        self.other_group = SignalGroup(
            id="group.b3RoZXI=",
            internal_id="other_int==",
            name="Family Chat",
        )
        self.store = GroceryStore(":memory:")

    def _enable_group(self, group: SignalGroup) -> ManagedChat:
        preset = default_chat_preset(group.name, kind="group")
        chat = ManagedChat(
            chat_key=f"group:{group.internal_id}",
            kind="group",
            recipient=group.id,
            group_internal_id=group.internal_id,
            signal_name=group.name,
            **preset,
        )
        return self.store.upsert_managed_chat(chat)

    async def test_multiple_groups_operate_independently_and_hot_reload(self) -> None:
        client = FakeSignalClient(
            groups=[self.grocery_group, self.todo_group, self.other_group],
            accounts=[self.own_number],
        )
        app = GroceryBotApp(BotConfig(), self.store, client)
        self.assertEqual(await app.discover_and_activate_account(), self.own_number)

        # Enable Groceries only at first
        self._enable_group(self.grocery_group)

        # Message to Groceries from another member (dataMessage)
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": "+15559876543",
                    "timestamp": 1001,
                    "dataMessage": {
                        "timestamp": 1001,
                        "message": "oat milk, apples",
                        "groupInfo": {"groupId": self.grocery_group.internal_id},
                    },
                },
            }
        )

        # Message to To-Do List BEFORE enabling it -> ignored
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 1002,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 1002,
                            "message": "ignored before enabled",
                            "groupInfo": {"groupId": self.todo_group.internal_id},
                        }
                    },
                },
            }
        )

        # Dynamically enable To-Do List (no restart!)
        self._enable_group(self.todo_group)

        # Message to To-Do List with a comma -> stays a single item!
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 1003,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 1003,
                            "message": "Pay bills, email landlord",
                            "groupInfo": {"groupId": self.todo_group.internal_id},
                        }
                    },
                },
            }
        )

        # Unrelated group & external DM -> ignored
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": "+15559876543",
                    "timestamp": 1004,
                    "dataMessage": {
                        "timestamp": 1004,
                        "message": "hey",
                        "groupInfo": {"groupId": self.other_group.internal_id},
                    },
                },
            }
        )
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": "+15559876543",
                    "timestamp": 1005,
                    "dataMessage": {"timestamp": 1005, "message": "direct message"},
                },
            }
        )

        # Recall both lists
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 1006,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 1006,
                            "message": "list",
                            "groupInfo": {"groupId": self.grocery_group.internal_id},
                        }
                    },
                },
            }
        )
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 1007,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 1007,
                            "message": "todo",
                            "groupInfo": {"groupId": self.todo_group.internal_id},
                        }
                    },
                },
            }
        )

        self.assertEqual(
            client.sent,
            [
                (self.own_number, self.grocery_group.id, "🛒 Added: oat milk, apples"),
                (self.own_number, self.todo_group.id, "✅ Added: Pay bills, email landlord"),
                (
                    self.own_number,
                    self.grocery_group.id,
                    "🛒 Groceries (2):\n1. oat milk\n2. apples",
                ),
                (
                    self.own_number,
                    self.todo_group.id,
                    "✅ To-Do List (1):\n1. Pay bills, email landlord",
                ),
            ],
        )

    async def test_loop_prevention_works_even_with_empty_emoji_and_different_timestamp(self) -> None:
        client = FakeSignalClient(groups=[self.todo_group], accounts=[self.own_number])
        app = GroceryBotApp(BotConfig(phone_number=self.own_number), self.store, client)
        self.store.upsert_managed_chat(
            ManagedChat(
                chat_key=f"group:{self.todo_group.internal_id}",
                kind="group",
                recipient=self.todo_group.id,
                group_internal_id=self.todo_group.internal_id,
                signal_name="To-Do List",
                display_name="To-Do List",
                emoji="",
                enabled=True,
                item_delimiter="",
            )
        )

        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 2001,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 2001,
                            "message": "Walk dog",
                            "groupInfo": {"groupId": self.todo_group.internal_id},
                        }
                    },
                },
            }
        )
        self.assertEqual(len(client.sent), 1)

        # Simulate echoed syncMessage arriving with an unknown timestamp and no emoji prefix
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "timestamp": 7777777,
                    "syncMessage": {
                        "sentMessage": {
                            "timestamp": 7777777,
                            "message": "Added: Walk dog",
                            "groupInfo": {"groupId": self.todo_group.internal_id},
                        }
                    },
                },
            }
        )
        self.assertEqual(len(client.sent), 1)

    async def test_legacy_env_seeding_and_note_to_self(self) -> None:
        cfg = BotConfig(
            phone_number=self.own_number,
            group_name="Groceries",
            allow_note_to_self=True,
        )
        client = FakeSignalClient(groups=[self.grocery_group], accounts=[self.own_number])
        app = GroceryBotApp(cfg, self.store, client)
        await app.seed_from_env_if_empty(self.own_number)

        self.assertIsNotNone(self.store.get_managed_chat(f"group:{self.grocery_group.internal_id}"))
        self.assertIsNotNone(self.store.get_managed_chat(f"self:{self.own_number}"))

        # Note to Self with UUID fallback works
        await app.process_payload(
            {
                "account": self.own_number,
                "envelope": {
                    "sourceNumber": self.own_number,
                    "sourceUuid": "self-uuid",
                    "timestamp": 3001,
                    "syncMessage": {
                        "sentMessage": {
                            "destinationUuid": "self-uuid",
                            "timestamp": 3001,
                            "message": "coffee beans",
                        }
                    },
                },
            }
        )
        self.assertEqual(client.sent, [(self.own_number, self.own_number, "📝 Added: coffee beans")])

        # Outgoing DM to someone else is ignored
        self.assertIsNone(
            extract_incoming_message(
                {
                    "account": self.own_number,
                    "envelope": {
                        "sourceNumber": self.own_number,
                        "sourceUuid": "self-uuid",
                        "timestamp": 3002,
                        "syncMessage": {
                            "sentMessage": {
                                "destinationNumber": "+15559999999",
                                "timestamp": 3002,
                                "message": "coffee beans",
                            }
                        },
                    },
                },
                self.own_number,
            )
        )


if __name__ == "__main__":
    unittest.main()
