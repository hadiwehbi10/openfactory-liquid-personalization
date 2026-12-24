"""Persist one receipt per work order ID. Registration never dispatches work."""

from __future__ import annotations

import json
import sqlite3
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

    def _connect(self) -> sqlite3.Connection:
        # Never silently recreate a missing file during a request.
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _lookup(db: sqlite3.Connection, order_id: str) -> OrderRecord | None:
        row = db.execute("SELECT * FROM work_orders WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            return None
        return OrderRecord(
            order=WorkOrder.from_json(row["order_json"]),
            recipe=LiquidRecipe(**json.loads(row["recipe_json"])),
            recipe_version=row["recipe_version"],
            received_at=row["received_at"],
            status=row["status"],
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
