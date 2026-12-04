"""Tests for SQLite list items, managed chats, and settings persistence."""

from pathlib import Path
import tempfile
import unittest

from bot.models import ManagedChat
from bot.store import GroceryStore


class GroceryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        self.store = GroceryStore(self.db_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_add_deduplicates_case_and_whitespace(self) -> None:
        added, dupes = self.store.add_items("group:1", ["Milk", "  sourdough   bread  "], "+1000")
        self.assertEqual(added, ["Milk", "sourdough bread"])
        self.assertEqual(dupes, [])

        added2, dupes2 = self.store.add_items("group:1", ["milk", "Sourdough Bread", "Eggs"], "+1000")
        self.assertEqual(added2, ["Eggs"])
        self.assertEqual(dupes2, ["milk", "Sourdough Bread"])

        items = [item.name for item in self.store.list_items("group:1")]
        self.assertEqual(items, ["Milk", "sourdough bread", "Eggs"])

    def test_chats_are_isolated_and_counts_reported(self) -> None:
        self.store.add_items("group:a", ["Apples", "Pears"])
        self.store.add_items("group:b", ["Call dentist"])

        self.assertEqual([i.name for i in self.store.list_items("group:a")], ["Apples", "Pears"])
        self.assertEqual([i.name for i in self.store.list_items("group:b")], ["Call dentist"])
        self.assertEqual(self.store.item_counts_by_chat(), {"group:a": 2, "group:b": 1})

    def test_remove_by_index_name_and_id(self) -> None:
        self.store.add_items("group:1", ["Milk", "Eggs", "Butter", "Cheese"])

        removed, missing = self.store.remove_items("group:1", ["1", "3", "99"])
        self.assertEqual(removed, ["Milk", "Butter"])
        self.assertEqual(missing, ["99"])
        self.assertEqual([i.name for i in self.store.list_items("group:1")], ["Eggs", "Cheese"])

        removed2, missing2 = self.store.remove_items("group:1", ["cheese", "bacon"])
        self.assertEqual(removed2, ["Cheese"])
        self.assertEqual(missing2, ["bacon"])

        remaining = self.store.list_items("group:1")
        self.assertEqual(len(remaining), 1)
        self.assertTrue(self.store.remove_item_by_id("group:1", remaining[0].id))
        self.assertFalse(self.store.remove_item_by_id("group:1", remaining[0].id))
        self.assertEqual(self.store.list_items("group:1"), [])

    def test_clear_returns_removed_count(self) -> None:
        self.store.add_items("group:1", ["Milk", "Eggs"])
        self.assertEqual(self.store.clear("group:1"), 2)
        self.assertEqual(self.store.list_items("group:1"), [])
        self.assertEqual(self.store.clear("group:1"), 0)

    def test_settings_and_managed_chats_roundtrip(self) -> None:
        self.assertIsNone(self.store.get_setting("phone_number"))
        self.store.set_setting("phone_number", "+15551234567")
        self.assertEqual(self.store.get_setting("phone_number"), "+15551234567")
        self.store.delete_setting("phone_number")
        self.assertIsNone(self.store.get_setting("phone_number"))

        todo_chat = ManagedChat(
            chat_key="group:todo123",
            kind="group",
            recipient="group.dG9kbzEyMw==",
            group_internal_id="todo123",
            signal_name="To-Do List",
            display_name="To-Do List",
            emoji="✅",
            enabled=True,
            item_delimiter="-",
            send_add_confirmation=True,
            list_keywords=("list", "todo", "tasks"),
            clear_keywords=("clear", "done"),
            help_keywords=("help",),
        )
        self.store.upsert_managed_chat(todo_chat)
        loaded = self.store.get_managed_chat("group:todo123")
        self.assertEqual(loaded, todo_chat)

        # Updating existing managed chat preserves key and overwrites fields
        updated = ManagedChat(**{**todo_chat.__dict__, "enabled": False, "emoji": "📌", "item_delimiter": ";"})
        self.store.upsert_managed_chat(updated)
        self.assertEqual(self.store.get_managed_chat("group:todo123"), updated)
        self.assertEqual(len(self.store.list_managed_chats()), 1)

    def test_migrates_legacy_split_commas_column_to_item_delimiter(self) -> None:
        import sqlite3

        legacy_path = str(Path(self.tmpdir.name) / "legacy.db")
        with sqlite3.connect(legacy_path) as conn:
            conn.execute(
                """
                CREATE TABLE managed_chats (
                    chat_key TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    group_internal_id TEXT,
                    signal_name TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    emoji TEXT NOT NULL DEFAULT '📝',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    split_commas INTEGER NOT NULL DEFAULT 1,
                    send_add_confirmation INTEGER NOT NULL DEFAULT 1,
                    list_keywords TEXT NOT NULL,
                    clear_keywords TEXT NOT NULL,
                    help_keywords TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO managed_chats VALUES
                    ('group:g', 'group', 'group.g=', 'g', 'Groceries', 'Groceries', '🛒', 1, 1, 1, 'list', 'clear', 'help', 'now'),
                    ('group:t', 'group', 'group.t=', 't', 'To-Do', 'To-Do', '✅', 1, 0, 1, 'list', 'clear', 'help', 'now')
                """
            )

        migrated = GroceryStore(legacy_path)
        self.assertEqual(migrated.get_managed_chat("group:g").item_delimiter, ",")
        self.assertEqual(migrated.get_managed_chat("group:t").item_delimiter, "")


if __name__ == "__main__":
    unittest.main()
