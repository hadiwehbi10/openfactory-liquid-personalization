"""Persist one receipt per work order ID. Registration never dispatches work."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .recipe import LiquidRecipe
from .work_order import RECIPE_VERSION, WorkOrder


class OrderConflict(ValueError):
    """The ID already belongs to a different product request."""


@dataclass(frozen=True, slots=True)
class OrderRecord:
    order: WorkOrder
    recipe: LiquidRecipe
    recipe_version: str
    received_at: str
    status: str
    station_id: str | None = None
    dispatch_at: str | None = None
    dispatch_note: str | None = None


@dataclass(frozen=True, slots=True)
class Registration:
    record: OrderRecord
    created: bool


class OrderRegister:
    """One local SQLite file shared by all callers of this register."""

    def __init__(self, path: Path):
        if str(path) == ":memory:":
            raise ValueError("Order registration requires a database file")
        self.path = Path(path).resolve()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS work_orders (
                    order_id TEXT PRIMARY KEY NOT NULL,
                    order_json TEXT NOT NULL,
                    recipe_json TEXT NOT NULL,
                    recipe_version TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    status TEXT NOT NULL
                )
            """)

            # A separate table keeps existing receipts readable.
            db.execute("""
                CREATE TABLE IF NOT EXISTS dispatches (
                    order_id TEXT PRIMARY KEY NOT NULL REFERENCES work_orders(order_id),
                    station_id TEXT NOT NULL,
                    dispatch_at TEXT NOT NULL,
                    note TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS fill_events (
                    order_id TEXT NOT NULL REFERENCES work_orders(order_id),
                    station_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    PRIMARY KEY (order_id, status)
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        # Never silently recreate a missing file during a request.
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.execute("PRAGMA foreign_keys = ON")
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _lookup(db: sqlite3.Connection, order_id: str) -> OrderRecord | None:
        row = db.execute(
            """SELECT w.*, d.station_id, d.dispatch_at, d.note
               FROM work_orders AS w LEFT JOIN dispatches AS d USING (order_id)
               WHERE w.order_id = ?""",
            (order_id,),
        ).fetchone()
        if row is None:
            return None
        return OrderRecord(
            order=WorkOrder.from_json(row["order_json"]),
            recipe=LiquidRecipe(**json.loads(row["recipe_json"])),
            recipe_version=row["recipe_version"],
            received_at=row["received_at"],
            status=row["status"],
            station_id=row["station_id"],
            dispatch_at=row["dispatch_at"],
            dispatch_note=row["note"],
        )

    def get(self, order_id: str) -> OrderRecord | None:
        """Read current information without submitting or changing an order."""
        with closing(self._connect()) as db:
            return self._lookup(db, order_id)

    def register(self, order: WorkOrder) -> Registration:
        """Save a validated order once or return its existing record on retry."""
        if not isinstance(order, WorkOrder):
            raise TypeError("Expected a validated WorkOrder")
        with closing(self._connect()) as db, db:
            # Serialize the lookup and insert even across independent processes.
            db.execute("BEGIN IMMEDIATE")
            existing = self._lookup(db, order.order_id)
            if existing is not None:
                if existing.order != order:
                    raise OrderConflict(f"Different request already uses {order.order_id}")
                return Registration(existing, created=False)

            record = OrderRecord(
                order=order,
                recipe=order.preview_recipe(),
                recipe_version=RECIPE_VERSION,
                received_at=datetime.now(timezone.utc).isoformat(),
                status="RECEIVED",
            )
            db.execute(
                """INSERT INTO work_orders
                   (order_id, order_json, recipe_json, recipe_version, received_at, status)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (order.order_id, order.to_json(), json.dumps(asdict(record.recipe)),
                 record.recipe_version, record.received_at, record.status),
            )
            return Registration(record, created=True)

    def reserve_dispatch(
        self, order_id: str, station_id: str, supports: Callable[[OrderRecord], bool]
    ) -> OrderRecord | None:
        """Return the saved request only to the caller that won the reservation.

        The capability check is local. No station call runs inside the transaction.
        """
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._lookup(db, order_id)
            if record is None:
                raise KeyError(order_id)
            if record.status != "RECEIVED" or record.station_id is not None:
                return None

            if not supports(record):
                status, note = "REJECTED", "Unsupported volume or recipe version"
            else:
                # One station per register. Hold the slot on uncertain outcomes.
                busy = db.execute(
                    """SELECT 1 FROM work_orders
                       WHERE status NOT IN ('RECEIVED', 'REJECTED', 'COMPLETE') LIMIT 1"""
                ).fetchone()
                if busy:
                    return None
                status, note = "DISPATCHING", "Reserved, awaiting station reply"

            db.execute(
                """INSERT INTO dispatches (order_id, station_id, dispatch_at, note)
                   VALUES (?, ?, ?, ?)""",
                (order_id, station_id, datetime.now(timezone.utc).isoformat(), note),
            )
            db.execute("UPDATE work_orders SET status = ? WHERE order_id = ?", (status, order_id))
            return record if status == "DISPATCHING" else None

    def record_reply(self, order_id: str, station_id: str, status: str) -> None:
        """Apply a single acknowledgement only to the matching reservation."""
        notes = {
            "ACCEPTED": "Station accepted the job",
            "REJECTED": "Station declined the job",
            "UNKNOWN": "Unconfirmed delivery, reconcile before further work",
        }
        if status not in notes:
            raise ValueError("Invalid dispatch outcome")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._lookup(db, order_id)
            if not record or record.status != "DISPATCHING" or record.station_id != station_id:
                raise ValueError("No matching pending dispatch")
            db.execute("UPDATE work_orders SET status = ? WHERE order_id = ?", (status, order_id))
            db.execute(
                "UPDATE dispatches SET note = ? WHERE order_id = ?", (notes[status], order_id)
            )

    def record_execution(self, order_id: str, station_id: str, status: str,
                         evidence: dict) -> None:
        """Atomically claim a single run or persist its outcome. No automatic restart."""
        transitions = {
            "RUNNING": "ACCEPTED",
            "COMPLETE": "RUNNING",
            "FAULT": "RUNNING",
            "UNKNOWN": "RUNNING",
        }
        if status not in transitions:
            raise ValueError("Invalid execution state")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._lookup(db, order_id)
            if (current is None or current.station_id != station_id
                    or current.status != transitions[status]):
                raise ValueError("Wrong station or unexpected order state")
            db.execute(
                """INSERT INTO fill_events
                   (order_id, station_id, status, recorded_at, evidence_json)
                   VALUES (?, ?, ?, ?, ?)""",
                (order_id, station_id, status, datetime.now(timezone.utc).isoformat(),
                 json.dumps(evidence, allow_nan=False)),
            )
            db.execute("UPDATE work_orders SET status = ? WHERE order_id = ?", (status, order_id))

    def execution_history(self, order_id: str) -> list[dict]:
        """Read the station's execution events in insertion order."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM fill_events WHERE order_id = ? ORDER BY rowid", (order_id,)
            )
            return [
                dict(order_id=row["order_id"], station_id=row["station_id"], status=row["status"],
                     recorded_at=row["recorded_at"], evidence=json.loads(row["evidence_json"]))
                for row in rows
            ]

    def next_received(self) -> str | None:
        """Find work in a dedicated virtual queue. reserve_dispatch still arbitrates."""
        with closing(self._connect()) as db:
            row = db.execute("""
                SELECT order_id FROM work_orders
                WHERE status = 'RECEIVED' AND NOT EXISTS (
                    SELECT 1 FROM work_orders
                    WHERE status NOT IN ('RECEIVED', 'REJECTED', 'COMPLETE')
                )
                ORDER BY received_at, rowid LIMIT 1
            """).fetchone()
            return row[0] if row else None
