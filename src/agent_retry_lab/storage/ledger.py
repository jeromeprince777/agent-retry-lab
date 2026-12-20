"""SQLAlchemy execution ledger working identically on SQLite and PostgreSQL."""

import threading
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from agent_retry_lab.domain.enums import (
    FaultType,
    LedgerStatus,
    OutcomeStatus,
    RecoveryDecision,
)
from agent_retry_lab.domain.errors import PayloadConflictError
from agent_retry_lab.domain.models import OperationIdentity
from agent_retry_lab.storage.models import (
    AttemptRow,
    AuditEventRow,
    Base,
    ExperimentRow,
    OperationRow,
    SessionRow,
)


@dataclass(frozen=True, slots=True)
class OperationSnapshot:
    """Immutable view of a persisted operation record."""

    operation_id: str
    session_id: str
    scope: str
    idempotency_key: str
    payload_hash: str
    status: LedgerStatus
    receipt: dict[str, Any] | None
    attempt_count: int
    last_error_type: str | None
    last_error_message: str | None


@dataclass(frozen=True, slots=True)
class ClaimResult:
    """Outcome of attempting to atomically claim an idempotency key."""

    claimed: bool
    snapshot: OperationSnapshot


def create_ledger_engine(database_url: str) -> Engine:
    """Create a configured SQLAlchemy engine for SQLite or PostgreSQL."""
    is_sqlite = database_url.startswith("sqlite")
    connect_args: dict[str, Any] = {}
    if is_sqlite:
        connect_args = {"timeout": 15.0, "check_same_thread": False}
    engine = create_engine(
        database_url,
        future=True,
        pool_pre_ping=not is_sqlite,
        connect_args=connect_args,
    )
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=15000")
            if ":memory:" not in database_url:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return engine


class SqlExecutionLedger:
    """Persistent execution ledger isolated from the synthetic target oracle."""

    def __init__(self, database_url: str = "sqlite:///:memory:") -> None:
        self.database_url = database_url
        self._is_sqlite = database_url.startswith("sqlite")
        self._engine = create_ledger_engine(database_url)
        self._session_factory = sessionmaker(
            bind=self._engine,
            expire_on_commit=False,
        )
        # In-process lock serializes SQLite write transactions cleanly across threads.
        self._sqlite_lock = threading.RLock()
        self.create_schema()

    def create_schema(self) -> None:
        Base.metadata.create_all(self._engine)

    def dispose(self) -> None:
        self._engine.dispose()

    def _to_snapshot(self, row: OperationRow) -> OperationSnapshot:
        return OperationSnapshot(
            operation_id=row.operation_id,
            session_id=row.session_id,
            scope=row.scope,
            idempotency_key=row.idempotency_key,
            payload_hash=row.payload_hash,
            status=LedgerStatus(row.status),
            receipt=dict(row.receipt_json) if row.receipt_json is not None else None,
            attempt_count=row.attempt_count,
            last_error_type=row.last_error_type,
            last_error_message=row.last_error_message,
        )

    def _ensure_session(
        self,
        db: Session,
        session_id: str,
        strategy: str = "unknown",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        existing = db.get(SessionRow, session_id)
        if existing is None:
            db.add(
                SessionRow(
                    session_id=session_id,
                    strategy=strategy,
                    metadata_json=metadata or {},
                )
            )
            db.flush()

    def ensure_session(
        self,
        session_id: str,
        *,
        strategy: str = "unknown",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._lock_ctx(), self._session_factory.begin() as db:
            self._ensure_session(db, session_id, strategy=strategy, metadata=metadata)

    def _lock_ctx(self) -> AbstractContextManager[object]:
        if self._is_sqlite:
            return self._sqlite_lock
        return nullcontext()

    def claim_operation(
        self,
        *,
        identity: OperationIdentity,
        payload_hash: str,
        strategy: str = "idempotency_recovery",
    ) -> ClaimResult:
        """Atomically claim an idempotency key or return existing state.

        Raises ``PayloadConflictError`` if the key exists with a different
        canonical payload hash.
        """
        with self._lock_ctx():
            try:
                with self._session_factory.begin() as db:
                    self._ensure_session(db, identity.session_id, strategy=strategy)
                    existing = db.scalar(
                        select(OperationRow).where(
                            OperationRow.scope == identity.scope,
                            OperationRow.idempotency_key == identity.idempotency_key,
                        )
                    )
                    if existing is not None:
                        if existing.payload_hash != payload_hash:
                            raise PayloadConflictError(
                                f"Idempotency key {identity.idempotency_key} reused "
                                "with different payload hash"
                            )
                        if existing.status == LedgerStatus.FAILED_RETRYABLE.value:
                            existing.status = LedgerStatus.IN_PROGRESS.value
                            existing.attempt_count += 1
                            existing.updated_at = datetime.now(UTC)
                            db.flush()
                            return ClaimResult(
                                claimed=True,
                                snapshot=self._to_snapshot(existing),
                            )
                        return ClaimResult(
                            claimed=False,
                            snapshot=self._to_snapshot(existing),
                        )

                    row = OperationRow(
                        operation_id=identity.operation_id,
                        session_id=identity.session_id,
                        scope=identity.scope,
                        step_id=identity.step_id,
                        tool_call_id=identity.tool_call_id,
                        tool_name=identity.tool_name,
                        idempotency_key=identity.idempotency_key,
                        payload_hash=payload_hash,
                        status=LedgerStatus.IN_PROGRESS.value,
                        attempt_count=1,
                    )
                    db.add(row)
                    db.flush()
                    return ClaimResult(claimed=True, snapshot=self._to_snapshot(row))
            except IntegrityError:
                # Another worker won the unique-constraint race; read its row.
                with self._session_factory.begin() as db:
                    winner = db.scalar(
                        select(OperationRow).where(
                            OperationRow.scope == identity.scope,
                            OperationRow.idempotency_key == identity.idempotency_key,
                        )
                    )
                    if winner is None:
                        raise RuntimeError(
                            "Operation row missing after unique-constraint race "
                            f"for key {identity.idempotency_key}"
                        ) from None
                    if winner.payload_hash != payload_hash:
                        raise PayloadConflictError(
                            f"Idempotency key {identity.idempotency_key} reused "
                            "with different payload hash"
                        ) from None
                    if winner.status == LedgerStatus.FAILED_RETRYABLE.value:
                        winner.status = LedgerStatus.IN_PROGRESS.value
                        winner.attempt_count += 1
                        winner.updated_at = datetime.now(UTC)
                        db.flush()
                        return ClaimResult(
                            claimed=True,
                            snapshot=self._to_snapshot(winner),
                        )
                    return ClaimResult(
                        claimed=False,
                        snapshot=self._to_snapshot(winner),
                    )

    def mark_completed(
        self,
        *,
        operation_id: str,
        receipt: dict[str, Any],
    ) -> OperationSnapshot:
        with self._lock_ctx(), self._session_factory.begin() as db:
            row = db.get(OperationRow, operation_id)
            if row is None:
                raise KeyError(f"Unknown operation_id: {operation_id}")
            row.status = LedgerStatus.COMPLETED.value
            row.receipt_json = dict(receipt)
            row.last_error_type = None
            row.last_error_message = None
            row.updated_at = datetime.now(UTC)
            db.flush()
            return self._to_snapshot(row)

    def mark_status(
        self,
        *,
        operation_id: str,
        status: LedgerStatus,
        error_type: str | None = None,
        error_message: str | None = None,
    ) -> OperationSnapshot:
        with self._lock_ctx(), self._session_factory.begin() as db:
            row = db.get(OperationRow, operation_id)
            if row is None:
                raise KeyError(f"Unknown operation_id: {operation_id}")
            row.status = status.value
            row.last_error_type = error_type
            row.last_error_message = error_message
            row.updated_at = datetime.now(UTC)
            db.flush()
            return self._to_snapshot(row)

    def get_operation(self, operation_id: str) -> OperationSnapshot | None:
        with self._lock_ctx(), self._session_factory() as db:
            row = db.get(OperationRow, operation_id)
            return self._to_snapshot(row) if row is not None else None

    def get_by_key(
        self, *, scope: str, idempotency_key: str
    ) -> OperationSnapshot | None:
        with self._lock_ctx(), self._session_factory() as db:
            row = db.scalar(
                select(OperationRow).where(
                    OperationRow.scope == scope,
                    OperationRow.idempotency_key == idempotency_key,
                )
            )
            return self._to_snapshot(row) if row is not None else None

    def record_attempt(
        self,
        *,
        operation_id: str,
        session_id: str,
        attempt_number: int,
        decision: RecoveryDecision,
        outcome: OutcomeStatus,
        duration_ms: float = 0.0,
        fault_type: FaultType | None = None,
        error_message: str | None = None,
    ) -> None:
        with self._lock_ctx(), self._session_factory.begin() as db:
            db.add(
                AttemptRow(
                    operation_id=operation_id,
                    session_id=session_id,
                    attempt_number=attempt_number,
                    fault_type=fault_type.value if fault_type is not None else None,
                    decision=decision.value,
                    outcome=outcome.value,
                    duration_ms=duration_ms,
                    error_message=error_message,
                )
            )

    def list_attempts(
        self, *, session_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._lock_ctx(), self._session_factory() as db:
            stmt = select(AttemptRow).order_by(AttemptRow.id.asc()).limit(limit)
            if session_id is not None:
                stmt = stmt.where(AttemptRow.session_id == session_id)
            rows = db.scalars(stmt).all()
            return [
                {
                    "id": r.id,
                    "operation_id": r.operation_id,
                    "session_id": r.session_id,
                    "attempt_number": r.attempt_number,
                    "fault_type": r.fault_type,
                    "decision": r.decision,
                    "outcome": r.outcome,
                    "duration_ms": r.duration_ms,
                    "error_message": r.error_message,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    def append_audit_event(
        self,
        *,
        session_id: str,
        event_type: str,
        operation_id: str | None = None,
        tool_name: str | None = None,
        attempt_number: int | None = None,
        fault_type: str | None = None,
        decision: str | None = None,
        outcome: str | None = None,
        duration_ms: float = 0.0,
        payload_redacted: dict[str, Any] | None = None,
    ) -> None:
        with self._lock_ctx(), self._session_factory.begin() as db:
            db.add(
                AuditEventRow(
                    session_id=session_id,
                    operation_id=operation_id,
                    event_type=event_type,
                    tool_name=tool_name,
                    attempt_number=attempt_number,
                    fault_type=fault_type,
                    decision=decision,
                    outcome=outcome,
                    duration_ms=duration_ms,
                    payload_redacted_json=payload_redacted or {},
                )
            )

    def list_audit_events(
        self, *, session_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._lock_ctx(), self._session_factory() as db:
            stmt = select(AuditEventRow).order_by(AuditEventRow.id.asc()).limit(limit)
            if session_id is not None:
                stmt = stmt.where(AuditEventRow.session_id == session_id)
            rows = db.scalars(stmt).all()
            return [
                {
                    "id": r.id,
                    "session_id": r.session_id,
                    "operation_id": r.operation_id,
                    "event_type": r.event_type,
                    "tool_name": r.tool_name,
                    "attempt_number": r.attempt_number,
                    "fault_type": r.fault_type,
                    "decision": r.decision,
                    "outcome": r.outcome,
                    "duration_ms": r.duration_ms,
                    "payload": r.payload_redacted_json,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    def save_experiment(
        self,
        *,
        experiment_id: str,
        name: str,
        seed: int,
        report: dict[str, Any],
        has_regressions: bool = False,
        status: str = "completed",
    ) -> None:
        with self._lock_ctx(), self._session_factory.begin() as db:
            existing = db.get(ExperimentRow, experiment_id)
            if existing is None:
                db.add(
                    ExperimentRow(
                        experiment_id=experiment_id,
                        name=name,
                        seed=seed,
                        status=status,
                        report_json=report,
                        has_regressions=has_regressions,
                    )
                )
            else:
                existing.report_json = report
                existing.has_regressions = has_regressions
                existing.status = status

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        with self._lock_ctx(), self._session_factory() as db:
            row = db.get(ExperimentRow, experiment_id)
            if row is None:
                return None
            return {
                "experiment_id": row.experiment_id,
                "name": row.name,
                "seed": row.seed,
                "status": row.status,
                "has_regressions": row.has_regressions,
                "report": row.report_json,
                "created_at": row.created_at.isoformat(),
            }

    def list_experiments(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock_ctx(), self._session_factory() as db:
            rows = db.scalars(
                select(ExperimentRow)
                .order_by(ExperimentRow.created_at.desc())
                .limit(limit)
            ).all()
            return [
                {
                    "experiment_id": r.experiment_id,
                    "name": r.name,
                    "seed": r.seed,
                    "status": r.status,
                    "has_regressions": r.has_regressions,
                    "report": r.report_json,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
