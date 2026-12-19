"""Independent synthetic target oracle backed by SQLite.

Deliberately kept separate from the harness execution ledger so bugs in
retry or idempotency logic cannot hide duplicate or missing side effects.
"""

import contextlib
import hashlib
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from agent_retry_lab.domain.models import AttachmentPayload, AttachmentReceipt


class TargetTool(Protocol):
    """Contract implemented by synthetic target tools and fault proxies."""

    @property
    def name(self) -> str: ...

    @property
    def supports_server_idempotency(self) -> bool: ...

    @property
    def supports_status_lookup(self) -> bool: ...

    async def execute(
        self,
        *,
        session_id: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Execute a tool operation against the target system."""
        ...

    async def lookup_status(self, *, idempotency_key: str) -> dict[str, Any] | None:
        """Read-only lookup checking if an operation already committed."""
        ...


class SideEffectRow(BaseModel):
    """Committed row read directly from the independent target oracle."""

    model_config = ConfigDict(frozen=True)

    id: int
    session_id: str
    tool_name: str
    idempotency_key: str | None
    filename: str
    content_sha256: str
    size_bytes: int
    mime_type: str
    created_at: str


def sha256_bytes(content: bytes) -> str:
    """Return hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(content).hexdigest()


class SqliteTargetOracle:
    """Append-only synthetic external attachment service stored in SQLite.

    By default ``supports_server_idempotency`` is ``False``, reproducing
    real-world non-idempotent endpoints like ``StoreFile`` in coder/coder#27646.
    """

    name = "attach_file"

    def __init__(
        self,
        db_path: Path | str,
        *,
        supports_server_idempotency: bool = False,
        supports_status_lookup: bool = True,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.supports_server_idempotency = supports_server_idempotency
        self.supports_status_lookup = supports_status_lookup
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, isolation_level="IMMEDIATE")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS attachments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    idempotency_key TEXT,
                    filename TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mime_type TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_attachments_session
                ON attachments (session_id)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_attachments_idem_key
                ON attachments (idempotency_key)
                """
            )
            conn.commit()

    def _row_to_receipt(self, row: sqlite3.Row) -> dict[str, Any]:
        receipt = AttachmentReceipt(
            attachment_id=int(row["id"]),
            session_id=str(row["session_id"]),
            filename=str(row["filename"]),
            content_sha256=str(row["content_sha256"]),
            size_bytes=int(row["size_bytes"]),
            status="attached",
            created_at=str(row["created_at"]),
        )
        return receipt.model_dump()

    async def execute(
        self,
        *,
        session_id: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        parsed = AttachmentPayload.model_validate(payload)
        now = datetime.now(UTC).isoformat()

        with self._lock, contextlib.closing(self._connect()) as conn:
            if self.supports_server_idempotency and idempotency_key is not None:
                existing = conn.execute(
                    "SELECT * FROM attachments WHERE idempotency_key = ? LIMIT 1",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return self._row_to_receipt(existing)

            cursor = conn.execute(
                """
                INSERT INTO attachments (
                    session_id,
                    tool_name,
                    idempotency_key,
                    filename,
                    content_sha256,
                    size_bytes,
                    mime_type,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    self.name,
                    idempotency_key,
                    parsed.filename,
                    parsed.content_sha256,
                    parsed.size_bytes,
                    parsed.mime_type,
                    now,
                ),
            )
            row_id = cursor.lastrowid
            conn.commit()
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ?",
                (row_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_receipt(row)

    async def lookup_status(self, *, idempotency_key: str) -> dict[str, Any] | None:
        if not self.supports_status_lookup:
            return None
        with self._lock, contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM attachments WHERE idempotency_key = ? LIMIT 1",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_receipt(row)

    def list_attachments(self, *, session_id: str | None = None) -> list[SideEffectRow]:
        """Inspect committed side effects directly (oracle ground truth)."""
        with self._lock, contextlib.closing(self._connect()) as conn:
            if session_id is None:
                rows = conn.execute(
                    "SELECT * FROM attachments ORDER BY id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM attachments WHERE session_id = ? ORDER BY id ASC",
                    (session_id,),
                ).fetchall()
        return [
            SideEffectRow(
                id=int(r["id"]),
                session_id=str(r["session_id"]),
                tool_name=str(r["tool_name"]),
                idempotency_key=(
                    str(r["idempotency_key"])
                    if r["idempotency_key"] is not None
                    else None
                ),
                filename=str(r["filename"]),
                content_sha256=str(r["content_sha256"]),
                size_bytes=int(r["size_bytes"]),
                mime_type=str(r["mime_type"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def count_attachments(self, *, session_id: str | None = None) -> int:
        return len(self.list_attachments(session_id=session_id))

    def clear(self) -> None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            conn.execute("DELETE FROM attachments")
            conn.commit()
