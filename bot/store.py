"""SQLite persistence layer for lists, managed Signal chats, and runtime settings."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator

from bot.models import ManagedChat, parse_keyword_csv


def normalize_item_name(name: str) -> str:
    """Return canonical whitespace-collapsed casefolded item key for matching."""
    return " ".join(name.strip().split()).casefold()


@dataclass(frozen=True)
class GroceryItem:
    """Single item stored in a chat's list."""

    id: int
    name: str
    added_by: str | None
    created_at: str

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "id": self.id,
            "name": self.name,
            "added_by": self.added_by,
            "created_at": self.created_at,
        }


class GroceryStore:
    """SQLite-backed store for list items, managed chat configs, and settings."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._memory_conn: sqlite3.Connection | None = None
        if db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:")
            self._memory_conn.row_factory = sqlite3.Row
        else:
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory_conn is not None:
            with self._memory_conn:
                yield self._memory_conn
            return

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            if self._memory_conn is None:
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_key TEXT NOT NULL,
                    name TEXT NOT NULL,
                    normalized_name TEXT NOT NULL,
                    added_by TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_items_chat_norm
                ON items (chat_key, normalized_name)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS managed_chats (
                    chat_key TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    group_internal_id TEXT,
                    signal_name TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    emoji TEXT NOT NULL DEFAULT '📝',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    split_commas INTEGER NOT NULL DEFAULT 1,
                    item_delimiter TEXT NOT NULL DEFAULT ',',
                    send_add_confirmation INTEGER NOT NULL DEFAULT 1,
                    list_keywords TEXT NOT NULL,
                    clear_keywords TEXT NOT NULL,
                    help_keywords TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(managed_chats)").fetchall()
            }
            if "item_delimiter" not in columns:
                conn.execute(
                    "ALTER TABLE managed_chats ADD COLUMN item_delimiter TEXT NOT NULL DEFAULT ','"
                )
                conn.execute(
                    """
                    UPDATE managed_chats
                    SET item_delimiter = CASE WHEN split_commas = 1 THEN ',' ELSE '' END
                    """
                )

    # ── Settings ──────────────────────────────────────────────────────

    def get_setting(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row is not None else None

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def delete_setting(self, key: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    # ── Managed chats ─────────────────────────────────────────────────

    @staticmethod
    def _row_to_managed_chat(row: sqlite3.Row) -> ManagedChat:
        return ManagedChat(
            chat_key=row["chat_key"],
            kind=row["kind"],
            recipient=row["recipient"],
            group_internal_id=row["group_internal_id"],
            signal_name=row["signal_name"],
            display_name=row["display_name"],
            emoji=row["emoji"],
            enabled=bool(row["enabled"]),
            item_delimiter=str(row["item_delimiter"]),
            send_add_confirmation=bool(row["send_add_confirmation"]),
            list_keywords=parse_keyword_csv(row["list_keywords"]),
            clear_keywords=parse_keyword_csv(row["clear_keywords"]),
            help_keywords=parse_keyword_csv(row["help_keywords"]),
        )

    def list_managed_chats(self) -> list[ManagedChat]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM managed_chats
                ORDER BY enabled DESC, display_name COLLATE NOCASE ASC
                """
            ).fetchall()
        return [self._row_to_managed_chat(row) for row in rows]

    def get_managed_chat(self, chat_key: str) -> ManagedChat | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM managed_chats WHERE chat_key = ?",
                (chat_key,),
            ).fetchone()
        return self._row_to_managed_chat(row) if row is not None else None

    def upsert_managed_chat(self, chat: ManagedChat) -> ManagedChat:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO managed_chats (
                    chat_key, kind, recipient, group_internal_id, signal_name,
                    display_name, emoji, enabled, split_commas, item_delimiter,
                    send_add_confirmation, list_keywords, clear_keywords, help_keywords, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_key) DO UPDATE SET
                    kind = excluded.kind,
                    recipient = excluded.recipient,
                    group_internal_id = excluded.group_internal_id,
                    signal_name = excluded.signal_name,
                    display_name = excluded.display_name,
                    emoji = excluded.emoji,
                    enabled = excluded.enabled,
                    split_commas = excluded.split_commas,
                    item_delimiter = excluded.item_delimiter,
                    send_add_confirmation = excluded.send_add_confirmation,
                    list_keywords = excluded.list_keywords,
                    clear_keywords = excluded.clear_keywords,
                    help_keywords = excluded.help_keywords,
                    updated_at = excluded.updated_at
                """,
                (
                    chat.chat_key,
                    chat.kind,
                    chat.recipient,
                    chat.group_internal_id,
                    chat.signal_name,
                    chat.display_name,
                    chat.emoji,
                    int(chat.enabled),
                    int(chat.item_delimiter == ","),
                    chat.item_delimiter,
                    int(chat.send_add_confirmation),
                    ",".join(chat.list_keywords),
                    ",".join(chat.clear_keywords),
                    ",".join(chat.help_keywords),
                    now,
                ),
            )
        return chat

    # ── List items ────────────────────────────────────────────────────

    def item_counts_by_chat(self) -> dict[str, int]:
        """Return item counts grouped by chat_key."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chat_key, COUNT(*) AS cnt FROM items GROUP BY chat_key"
            ).fetchall()
        return {str(row["chat_key"]): int(row["cnt"]) for row in rows}

    def list_items(self, chat_key: str) -> list[GroceryItem]:
        """Return items in insertion order for a given chat."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, name, added_by, created_at
                FROM items
                WHERE chat_key = ?
                ORDER BY id ASC
                """,
                (chat_key,),
            ).fetchall()
        return [
            GroceryItem(
                id=row["id"],
                name=row["name"],
                added_by=row["added_by"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def add_items(
        self,
        chat_key: str,
        items: list[str],
        added_by: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Insert non-duplicate items and return (added, already_present)."""
        added: list[str] = []
        duplicates: list[str] = []
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            existing_rows = conn.execute(
                "SELECT normalized_name FROM items WHERE chat_key = ?",
                (chat_key,),
            ).fetchall()
            seen = {row["normalized_name"] for row in existing_rows}

            for raw in items:
                cleaned = " ".join(raw.strip().split())
                if not cleaned:
                    continue
                norm = normalize_item_name(cleaned)
                if norm in seen:
                    duplicates.append(cleaned)
                    continue
                seen.add(norm)
                conn.execute(
                    """
                    INSERT INTO items (chat_key, name, normalized_name, added_by, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (chat_key, cleaned, norm, added_by, now),
                )
                added.append(cleaned)

        return added, duplicates

    def remove_item_by_id(self, chat_key: str, item_id: int) -> bool:
        """Delete a single item by its database primary key."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM items WHERE chat_key = ? AND id = ?",
                (chat_key, item_id),
            )
            return cursor.rowcount > 0

    def remove_items(
        self,
        chat_key: str,
        selectors: list[str],
    ) -> tuple[list[str], list[str]]:
        """Remove items by 1-based position or case-insensitive name."""
        removed: list[str] = []
        not_found: list[str] = []

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, name, normalized_name
                FROM items
                WHERE chat_key = ?
                ORDER BY id ASC
                """,
                (chat_key,),
            ).fetchall()

            ids_to_delete: list[int] = []
            deleted_ids: set[int] = set()

            for selector in selectors:
                cleaned = " ".join(selector.strip().split())
                if not cleaned:
                    continue

                matched_row: sqlite3.Row | None = None
                if cleaned.isdigit():
                    index = int(cleaned) - 1
                    if 0 <= index < len(rows):
                        matched_row = rows[index]
                else:
                    target_norm = normalize_item_name(cleaned)
                    for row in rows:
                        if row["normalized_name"] == target_norm:
                            matched_row = row
                            break

                if matched_row is None:
                    not_found.append(cleaned)
                    continue

                row_id = matched_row["id"]
                if row_id not in deleted_ids:
                    deleted_ids.add(row_id)
                    ids_to_delete.append(row_id)
                    removed.append(matched_row["name"])

            if ids_to_delete:
                placeholders = ", ".join("?" for _ in ids_to_delete)
                conn.execute(
                    f"DELETE FROM items WHERE chat_key = ? AND id IN ({placeholders})",
                    (chat_key, *ids_to_delete),
                )

        return removed, not_found

    def clear(self, chat_key: str) -> int:
        """Delete all items for a chat and return how many were removed."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM items WHERE chat_key = ?",
                (chat_key,),
            )
            return cursor.rowcount
