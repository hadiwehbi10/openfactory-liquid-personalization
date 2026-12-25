"""Serve the read-only demo view in its own container."""

from pathlib import Path

from liquid_personalization_app.operator_view import create_operator_site


if __name__ == "__main__":
    app = create_operator_site(Path("/data/customer/virtual.sqlite3"), Path("/reports/comparisons"))
    app.run(host="0.0.0.0", port=4000, debug=False, use_reloader=False)
