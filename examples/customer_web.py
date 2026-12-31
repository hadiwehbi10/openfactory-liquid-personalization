"""Opt-in virtual customer website. No playground routes or hardware adapters."""

from pathlib import Path
import os
from secrets import token_bytes

from flask import Flask

from liquid_personalization_app.customer import install_customer_routes
from liquid_personalization_app.order_register import OrderRegister


def create_site(folder: Path, *, sdk_demo=False, app_led=False, hybrid=False) -> Flask:
    key = folder / "customer.key"
    if not key.exists():
        with key.open("xb") as stream:
            stream.write(token_bytes(32))
    secret = key.read_bytes()
    if len(secret) != 32:
        raise RuntimeError("Invalid customer session key")
    app = Flask("liquid_personalization_app")
    app.config.update(SECRET_KEY=secret, SESSION_COOKIE_NAME="ofa_virtual_customer",
                      SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=8192,
                      SESSION_REFRESH_EACH_REQUEST=False)
    install_customer_routes(app, OrderRegister(folder / "virtual.sqlite3"))
    if sdk_demo:
        from flask import abort, request
        cookie = "ofa_hybrid" if hybrid else "ofa_app_led" if app_led else "ofa_sdk_customer"
        app.config.update(SDK_DEMO=True, APP_LED=app_led, HYBRID=hybrid,
                          SESSION_COOKIE_NAME=cookie)

        @app.before_request
        def supported_volume():
            if request.endpoint == "create_order" and request.form.get("volume_ml") != "250":
                abort(400, "This virtual demo accepts 250 mL only.")
    return app


if __name__ == "__main__":
    site = create_site(Path("/data/customer"), sdk_demo=os.getenv("OFA_SDK_DEMO") == "1",
                       app_led=os.getenv("OFA_APP_LED") == "1",
                       hybrid=os.getenv("OFA_HYBRID") == "1")
    site.run(host="0.0.0.0", port=4000, debug=False, use_reloader=False)
