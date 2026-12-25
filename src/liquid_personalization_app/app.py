"""OpenFactory Flask app for personalized liquid product orders."""

from __future__ import annotations

import os

from flask import Flask, jsonify, render_template, request
from openfactory.apps.ofa_flask_app import OpenFactoryFlaskApp
from openfactory.kafka import KSQLDBClient

from liquid_personalization_app.customer import install_customer_routes
from liquid_personalization_app.r4_review import R4Review
from liquid_personalization_app.pwm_review import ScopeReview
from liquid_personalization_app.station import get_station_backend
from liquid_personalization_app.station.base import StationUnavailable


class LiquidPersonalizationApp(OpenFactoryFlaskApp):
    """OpenFactory app with an embedded Flask interface."""

    def create_flask_app(self) -> Flask:
        """Create the Flask app used by the OpenFactory runtime."""

        return Flask(__name__)

    def configure_routes(self) -> None:
        """Configure the web routes for the liquid personalization app."""

        # ==========================================================
        # CUSTOMER INTERFACE
        # ==========================================================

        # This deployment stays preview-only, including in real station mode.
        install_customer_routes(self.app)

        # ==========================================================
        # FACTORY PLAYGROUND
        # ==========================================================

        mode = os.getenv("STATION_MODE", "simulation").strip().lower()
        real = mode == "real"
        # Deployment policy, never a request parameter. The lab UI starts
        # in monitoring mode even if the browser has cached an older script.
        enabled = mode == "simulation" or (
            real and os.getenv("STATION_COMMANDS_ENABLED", "").strip().lower() == "true"
        )

        review = None
        scope = None
        if real and os.getenv("UNLOADED_PWM_REVIEW") == "1":
            enabled = False
            if os.getenv("UNLOADED_R4_REVIEW") != "1":
                scope = ScopeReview()
        elif real and os.getenv("UNLOADED_R4_REVIEW") == "1":
            enabled = False  # No broad permission, even if misconfigured.
            review = R4Review()

        @self.app.get("/playground")
        def playground() -> str:
            practice = request.args.get("mode") == "simulation"
            # A preview may seed the local animation only. Never restore a lab command.
            speed = request.args.get("speed", type=int) if practice else None
            initial_speed = (speed if speed and 1 <= speed <= 100 else 40) if practice else 0
            return render_template("playground/index.html", practice=practice, has_lab=real,
                                   scope=bool(scope and not practice), initial_speed=initial_speed,
                                   station_mode="simulation" if practice else mode)

        @self.app.get("/api/playground/state")
        def playground_state():
            station = get_station_backend()
            read = station.get_state
            snapshot, phase, cycle = review.status(read) if review else (read(), None, None)
            extra = {"scope": scope.snapshot(station, snapshot)} if scope else {}
            response = jsonify(**snapshot, **extra, station_mode=mode, commands_enabled=enabled,
                               r4_review=phase, r4_cycle=cycle)
            response.headers["Cache-Control"] = "no-store"
            return response

        @self.app.post("/api/playground/conveyor/scope")
        def scope_command():
            if not scope:
                return jsonify(error="Scope output disabled"), 403
            try:
                return scope.submit(get_station_backend)
            except Exception:
                self.app.logger.exception("Scope request unconfirmed")
                return jsonify(error="Output unknown. Verify locally."), 503

        def command(action: str):
            if not enabled and review is None:
                return jsonify(error="Station is monitoring only"), 403
            try:
                if review is not None:
                    return review.command(action, get_station_backend)
                # Only the four routes below select an action.
                snapshot = getattr(get_station_backend(), action)()
            except StationUnavailable:
                return jsonify(error="OPTA unavailable. Request refused."), 503
            except Exception:
                self.app.logger.exception("Station request failed: %s", action)
                return jsonify(error="Command outcome unknown. Do not retry automatically."), 502
            if real:
                # SDK assignment is not confirmation of an OPC UA write.
                # In particular, never use the returned cache to confirm motion.
                self.app.logger.info("Submitted %s. Physical outcome unverified.", action)
                return jsonify(outcome="unconfirmed"), 202
            return jsonify(snapshot)

        @self.app.post("/api/playground/conveyor/start")
        def start_conveyor():
            return command("start_conveyor")

        @self.app.post("/api/playground/conveyor/stop")
        def stop_conveyor():
            return command("stop_conveyor")

        @self.app.post("/api/playground/stopper/engage")
        def engage_stopper():
            return command("engage_stopper")

        @self.app.post("/api/playground/stopper/release")
        def release_stopper():
            return command("release_stopper")

        # ==========================================================
        # HEALTH
        # ==========================================================

        @self.app.get("/health")
        def health() -> dict[str, str]:
            return {
                "status": "ok",
            }


def create_app(
    test_mode: bool = True,
) -> LiquidPersonalizationApp:
    """Create the OpenFactory Flask app.

    The default test_mode=True lets the app run locally
    without requiring a full OpenFactory/Kafka environment.
    """

    return LiquidPersonalizationApp(
        ksqlClient=KSQLDBClient(
            os.getenv(
                "KSQLDB_URL",
                "http://localhost:8088",
            )
        ),
        bootstrap_servers=os.getenv(
            "KAFKA_BROKER",
            "localhost:9092",
        ),
        asset_router_url=os.getenv(
            "ASSET_ROUTER_URL"
        ),
        loglevel=os.getenv(
            "LOG_LEVEL",
            "INFO",
        ),
        test_mode=test_mode,
    )


def main() -> None:
    """Run the OpenFactory Flask application."""

    test_mode = (
        os.getenv(
            "OPENFACTORY_TEST_MODE",
            "false",
        ).lower()
        == "true"
    )

    app = create_app(
        test_mode=test_mode
    )

    if os.getenv("STATION_MODE", "simulation").strip().lower() == "real":
        get_station_backend()

    app.run()


if __name__ == "__main__":
    main()