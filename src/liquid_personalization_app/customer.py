"""Shared customer pages. Only the isolated virtual site supplies a register."""

from secrets import token_hex

from flask import Flask, abort, redirect, render_template, request, session, url_for

from .order_register import OrderConflict, OrderRegister
from .work_order import WorkOrder

STEPS = (
    "Create personalized product order",
    "Feed empty bottle into conveyor",
    "Move bottle to filling station",
    "Detect bottle presence",
    "Dispense red, green, blue, and base liquid according to recipe",
    "Move bottle to labeling station",
    "Apply or print custom label",
    "Mark order as complete",
)


def install_customer_routes(app: Flask, register: OrderRegister | None = None) -> None:
    enabled = register is not None

    @app.get("/")
    def index():
        return render_template("index.html", virtual=enabled,
                               recent=session.get("receipts", []) if enabled else [])

    def preview(order):
        red, green, blue = bytes.fromhex(order.color_hex[1:])
        return render_template(
            "order_result.html", virtual=enabled, order_id=order.order_id,
            color_hex=order.color_hex, red=red, green=green, blue=blue,
            volume_ml=order.volume_ml, label_text=order.label_text,
            recipe=order.preview_recipe(), production_steps=STEPS,
        )

    @app.post("/order")
    def create_order():
        fields = {"color", "volume_ml", "label_text"}
        if (set(request.form) != fields or request.files
                or any(len(request.form.getlist(k)) != 1 for k in fields)):
            abort(400, "Use the three product fields only.")
        try:
            order = WorkOrder.from_form(order_id="V-" + token_hex(12), **request.form.to_dict())
        except ValueError:
            abort(400, "Check the color, bottle size and label.")
        if not enabled:
            return preview(order)
        if len(order.label_text) > 80:
            abort(400, "Use at most 80 characters for this preview.")
        # The signed session binds the product to this browser before registration.
        session.permanent = True
        session["draft"] = order.to_json()
        return redirect(url_for("review_order", key=order.order_id), code=303)

    if register is None:
        return

    @app.after_request
    def private_page(response):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def current_draft(key):
        data = session.get("draft")
        if not data:
            abort(404)
        order = WorkOrder.from_json(data)
        if order.order_id != key:
            abort(409, "This preview has been replaced. Open your latest preview.")
        return order

    @app.get("/preview/<key>")
    def review_order(key):
        if key in session.get("receipts", []):
            return redirect(url_for("order_status", key=key), code=303)
        return preview(current_draft(key))

    @app.post("/submit/<key>")
    def submit_order(key):
        # Only the server-issued preview ID is accepted. No client job overrides.
        if (request.args or request.get_data()
                or request.headers.get("Sec-Fetch-Site") == "cross-site"):
            abort(400)
        ids = session.get("receipts", [])
        if key not in ids:
            try:
                register.register(current_draft(key))
            except OrderConflict:
                abort(409, "Order ID conflict. The original order is unchanged.")
            session["receipts"] = [key, *ids[:9]]
            session.pop("draft", None)
        return redirect(url_for("order_status", key=key), code=303)

    @app.get("/orders/<key>")
    def order_status(key):
        if key not in session.get("receipts", []):
            abort(404)
        record = register.get(key)
        if record is None:
            abort(404)
        events = register.execution_history(key)
        evidence = events[-1]["evidence"] if events else {}
        return render_template("order_status.html", record=record, order=record.order,
                               evidence=evidence,
                               pending=record.status in {"RECEIVED", "DISPATCHING",
                                                         "ACCEPTED", "RUNNING"})
