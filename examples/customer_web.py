"""Opt-in virtual customer website. No playground routes or hardware adapters."""

from pathlib import Path
from secrets import token_bytes

from flask import Flask

from liquid_personalization_app.customer import install_customer_routes
from liquid_personalization_app.order_register import OrderRegister


def create_site(folder: Path) -> Flask:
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
    return app


if __name__ == "__main__":
    create_site(Path("/data/customer")).run(host="0.0.0.0", port=4000,
                                            debug=False, use_reloader=False)
