"""Tests for per-chat command parsing and formatting."""

import unittest

from bot.commands import handle_message
from bot.models import ManagedChat, default_chat_preset
from bot.store import GroceryStore


def _make_chat(name: str, chat_key: str = "group:abc", **overrides: object) -> ManagedChat:
    preset = default_chat_preset(name, kind="group")
    fields = {
        "chat_key": chat_key,
        "kind": "group",
        "recipient": "group.abc=",
        "group_internal_id": "abc",
        "signal_name": name,
        **preset,
        **overrides,
    }
    return ManagedChat(**fields)


class CommandHandlingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.grocery_chat = _make_chat("Groceries", chat_key="group:groceries")
        self.todo_chat = _make_chat("To-Do List", chat_key="group:todo")
        self.store = GroceryStore(":memory:")

    def _send(self, text: str, chat: ManagedChat | None = None) -> str | None:
        return handle_message(
            text=text,
            chat=chat or self.grocery_chat,
            sender="+15550000001",
            store=self.store,
        )

    def test_add_and_recall_grocery_list(self) -> None:
        self.assertEqual(self._send("list"), "🛒 Groceries is empty.")

        self.assertEqual(self._send("milk"), "🛒 Added: milk")
        self.assertEqual(
            self._send("eggs, sourdough bread"),
            "🛒 Added: eggs, sourdough bread",
        )
        self.assertEqual(
            self._send("list"),
            "🛒 Groceries (3):\n1. milk\n2. eggs\n3. sourdough bread",
        )
        self.assertEqual(
            self._send("GROCERIES"),
            "🛒 Groceries (3):\n1. milk\n2. eggs\n3. sourdough bread",
        )

    def test_todo_dash_delimiter_handles_dashed_lists_and_hyphens(self) -> None:
        msg = (
            "- Mop \n"
            "- Clean microwave\n"
            "- Fold and put laundry away \n"
            "- Put oil in van "
        )
        self.assertEqual(
            self._send(msg, chat=self.todo_chat),
            "✅ Added: Mop, Clean microwave, Fold and put laundry away, Put oil in van",
        )
        # Single-line "- item" adds when '-' is the delimiter (does not trigger remove)
        self.assertEqual(
            self._send("- Pick up dry-cleaning", chat=self.todo_chat),
            "✅ Added: Pick up dry-cleaning",
        )
        # Commas and hyphenated words stay intact; inline ' - ' splits cleanly
        self.assertEqual(
            self._send("Call dentist, ask about Tuesday - Check-in with doctor", chat=self.todo_chat),
            "✅ Added: Call dentist, ask about Tuesday, Check-in with doctor",
        )
        self.assertEqual(
            self._send("todo", chat=self.todo_chat),
            "✅ To-Do List (7):\n"
            "1. Mop\n"
            "2. Clean microwave\n"
            "3. Fold and put laundry away\n"
            "4. Put oil in van\n"
            "5. Pick up dry-cleaning\n"
            "6. Call dentist, ask about Tuesday\n"
            "7. Check-in with doctor",
        )
        # Explicit remove still works
        self.assertEqual(self._send("got Mop", chat=self.todo_chat), "✅ Removed: Mop")
        # Bot prefix for To-Do List is ignored to prevent self-reply loops
        self.assertIsNone(self._send("✅ Added: fake loop", chat=self.todo_chat))

    def test_custom_semicolon_and_blank_delimiters(self) -> None:
        semi_chat = _make_chat("Hardware", chat_key="group:hw", item_delimiter=";")
        self.assertEqual(
            self._send("2x4 lumber; wood glue; nails, 2 inch", chat=semi_chat),
            "📝 Added: 2x4 lumber, wood glue, nails, 2 inch",
        )
        self.assertEqual(
            self._send("list", chat=semi_chat),
            "📝 Hardware (3):\n1. 2x4 lumber\n2. wood glue\n3. nails, 2 inch",
        )

        newline_chat = _make_chat("Notes", chat_key="group:notes", item_delimiter="")
        self.assertEqual(
            self._send("alpha, beta; gamma", chat=newline_chat),
            "📝 Added: alpha, beta; gamma",
        )

    def test_multiline_bullets_and_duplicates(self) -> None:
        reply = self._send("* apples\n• bananas\napples")
        self.assertEqual(reply, "🛒 Added: apples, bananas")

        reply2 = self._send("Apples, coffee")
        self.assertEqual(reply2, "🛒 Added: coffee (already on list: Apples)")

    def test_remove_variants(self) -> None:
        self._send("milk, eggs, sourdough bread, butter")

        self.assertEqual(self._send("remove 2"), "🛒 Removed: eggs")
        self.assertEqual(self._send("- butter"), "🛒 Removed: butter")
        self.assertEqual(self._send("got sourdough bread"), "🛒 Removed: sourdough bread")
        self.assertEqual(self._send("rm 99"), "🛒 Not found: 99")
        self.assertEqual(self._send("list"), "🛒 Groceries (1):\n1. milk")

    def test_clear_add_override_comments_and_bot_marker(self) -> None:
        self.assertIsNone(self._send("// I am heading to the store"))
        self.assertIsNone(self._send("# reminder"))
        self.assertIsNone(self._send("🛒 Added: fake loop"))
        self.assertEqual(self._send("list"), "🛒 Groceries is empty.")

        self.assertEqual(self._send("add list"), "🛒 Added: list")
        self.assertEqual(self._send("list"), "🛒 Groceries (1):\n1. list")
        self.assertEqual(self._send("done"), "🛒 Cleared 1 item from Groceries.")
        self.assertEqual(self._send("clear"), "🛒 Groceries was already empty.")

    def test_quiet_add_confirmation_disabled(self) -> None:
        quiet_chat = _make_chat(
            "Groceries",
            chat_key="group:quiet",
            send_add_confirmation=False,
            item_delimiter="",
        )
        self.assertIsNone(self._send("chips, salsa", chat=quiet_chat))
        self.assertEqual(
            self._send("list", chat=quiet_chat),
            "🛒 Groceries (1):\n1. chips, salsa",
        )


if __name__ == "__main__":
    unittest.main()
