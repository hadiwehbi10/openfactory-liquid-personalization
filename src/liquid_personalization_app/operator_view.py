"""Read the virtual work register without starting a station or creating a database."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from flask import Flask, abort, render_template

from .control_comparison import comparison_rows
from .interruption_evidence import read_interruptions
from .work_order import WorkOrder

PENDING = {"RECEIVED", "DISPATCHING", "ACCEPTED", "RUNNING"}


def read_snapshot(path: Path, key: str | None):
    """Keep the order status and its execution events in the same SQLite snapshot."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True,
                                 timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        recent = db.execute("""
            SELECT order_id, status FROM work_orders
            ORDER BY received_at DESC, rowid DESC LIMIT 10
        """).fetchall()
        if key is None:
            if not recent:
                return recent, None
            key = recent[0]["order_id"]
        row = db.execute("""
            SELECT w.order_json, w.status, w.received_at, d.station_id, d.note
            FROM work_orders w LEFT JOIN dispatches d USING (order_id)
            WHERE w.order_id = ?
        """, (key,)).fetchone()
        if row is None:
            return recent, None
        events = db.execute("""
            SELECT status, recorded_at, evidence_json FROM fill_events
            WHERE order_id = ? AND station_id = ? ORDER BY rowid
        """, (key, row["station_id"])).fetchall()

    report = None
    if (row["status"] in {"COMPLETE", "FAULT"} and events
            and events[-1]["status"] == row["status"]):
        data = json.loads(events[-1]["evidence_json"])
        if data.get("order_id") == key and data.get("station_id") == row["station_id"]:
            report = data
    return recent, dict(order=WorkOrder.from_json(row["order_json"]), status=row["status"],
                        station=row["station_id"], note=row["note"],
                        received=row["received_at"], events=events, report=report)


def create_operator_site(path: Path, reports: Path | None = None) -> Flask:
    """Separate, local-only site. No POST handlers, command APIs or customer sessions."""
    app = Flask("liquid_personalization_app", static_folder=None)

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'"
        )
        return response

    @app.get("/")
    @app.get("/orders/<key>")
    def station(key=None):
        try:
            recent, job = read_snapshot(path, key)
        except (sqlite3.Error, ValueError):
            app.logger.exception("Cannot read the virtual order register")
            return "Order register unavailable. Refresh to retry.", 503
        if key is not None and job is None:
            abort(404)
        comparison = interruptions = None
        if reports and job and job["status"] == "COMPLETE" and job["report"]:
            comparison = comparison_rows(reports, job["order"])
            interruptions = read_interruptions(reports, job["order"])
        refresh = key is None or job["status"] in PENDING
        return render_template("operator.html", recent=recent, job=job, pinned=key is not None,
                               refresh=refresh, comparison=comparison, interruptions=interruptions)

    return app
