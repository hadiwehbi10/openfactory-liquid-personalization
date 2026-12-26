
"""OpenFactory adapter for the physical liquid-personalization station.

Control path:
    Flask API -> OpenFactory Asset -> OpenFactory infrastructure
    -> OPC UA gateway -> Arduino OPTA -> physical relay output

Observation path:
    Physical sensor -> Arduino OPTA -> OPC UA gateway
    -> OpenFactory Asset -> Flask API

The Arduino OPTA is responsible for physical I/O execution.

This adapter provides supervisory command requests and state
observations. It does not independently verify actuator motion,
implement a local safety watchdog, or guarantee data freshness.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from liquid_personalization_app.fill_station import FillReport
    from liquid_personalization_app.mes import Capabilities, FillBottle

from liquid_personalization_app.station.base import StationState, StationUnavailable


class OpenFactoryStation:
    """Communicate with the physical station through OpenFactory.

    The station is represented by the OPTA-LAB-001 asset.

    Relay commands are submitted through the OpenFactory SDK.
    Sensor and relay attributes are retrieved through the same SDK.

    Reported values must not be confused with independently
    verified physical equipment states.
    """

    ASSET_UUID = "OPTA-LAB-001"

    def __init__(self, asset: Any | None = None) -> None:
        """Initialize the OpenFactory station adapter.

        Args:
            asset: Optional OpenFactory-compatible asset object.
                A fake asset can be injected for unit testing.

        The real implementation connects to OpenFactory services
        using environment-provided configuration.
        """
        if asset is not None:
            self._asset = asset
            return

        from openfactory.assets import Asset
        from openfactory.kafka import KSQLDBClient

        self._asset = Asset(
            self.ASSET_UUID,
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
        )

    @property
    def capabilities(self) -> Capabilities:
        """Manual I/O does not establish support for a measured fill."""
        from liquid_personalization_app.mes import Capabilities

        return Capabilities(self.ASSET_UUID, frozenset(), frozenset())

    async def execute(self, job: FillBottle) -> FillReport:
        """Also refuse direct execution if a caller bypasses dispatch."""
        raise StationUnavailable("Physical dosing and volume feedback are unverified")

    @staticmethod
    def _sensor_detected(raw_value: Any) -> bool:
        """Convert an active-low sensor reading to detection state.

        The laboratory photoelectric sensors use:

            HIGH / True  -> no bottle detected
            LOW / False  -> bottle detected

        The dashboard expects the opposite logical representation:

            True  -> bottle detected
            False -> no bottle detected

        This method only converts the signal. It does not
        validate whether the reading is recent.
        """
        return not OpenFactoryStation._read_bool(raw_value)

    @staticmethod
    def _read_bool(attribute: Any) -> bool:
        """Normalize a boolean value returned by OpenFactory.

        OpenFactory attributes may expose their value through
        a .value property. Test doubles can provide plain values.

        Unexpected representations raise ValueError rather
        than silently producing an incorrect equipment state.
        """
        value = getattr(attribute, "value", attribute)

        if isinstance(value, bool):
            return value

        if (
            isinstance(value, str)
            and value.strip().lower() in ("true", "false")
        ):
            return value.strip().lower() == "true"

        raise ValueError(
            f"Unexpected boolean value: {value!r}"
        )

    def _availability(self) -> str:
        attr = getattr(self._asset, "avail", None)
        value = getattr(attr, "value", attr)
        status = value.strip().upper() if isinstance(value, str) else ""
        return status if status in ("AVAILABLE", "UNAVAILABLE") else "UNKNOWN"

    def _ensure_available(self) -> None:
        # This is a snapshot, not a delivery guarantee or a hardware interlock.
        if self._availability() != "AVAILABLE":
            raise StationUnavailable("OPTA not AVAILABLE: actuator command refused")

    def get_state(self) -> StationState:
        """Do not present cached outputs as known after a communication loss."""
        availability = self._availability()
        if availability != "AVAILABLE":
            return {
                "opta_availability": availability,
                "sensor1_detected": None,
                "sensor2_detected": None,
                "conveyor_running": None,
                "stopper_engaged": None,
            }
        return {
            "opta_availability": availability,
            "sensor1_detected": self._sensor_detected(
                self._asset.digital_input_i1
            ),

            "sensor2_detected": self._sensor_detected(
                self._asset.digital_input_i2
            ),

            "conveyor_running": self._read_bool(
                self._asset.relay_2
            ),

            "stopper_engaged": self._read_bool(
                self._asset.relay_4
            ),
        }

    def scope_status(self) -> int:
        """Firmware ticket and commanded duty. Never infer motor speed."""
        attr = getattr(self._asset, "pwm_bench_status", None)
        word = getattr(attr, "value", attr)
        if isinstance(word, str) and word.isascii() and word.isdecimal() and len(word) <= 10:
            word = int(word)
        if type(word) is not int or not 128 <= word <= 0x7fffffff or (word & 127) > 100:
            return 0
        return word

    def send_scope_request(self, word: int) -> None:
        self._ensure_available()
        if type(word) is not int or not 0 <= word <= 0x7fffffff:
            raise ValueError("Invalid scope word")
        if word and (word < 128 or not 1 <= (word & 127) <= 100):
            raise ValueError("Invalid ticket or duty")
        if getattr(self._asset, "pwm_bench_request", None) is None:
            raise StationUnavailable("Scope request node missing")
        self._asset.pwm_bench_request = word

    def start_conveyor(self) -> StationState:
        """Request conveyor activation through OpenFactory.

        The activation request is rejected unless OpenFactory
        currently reports OPTA availability as AVAILABLE.

        Returning a station state does not confirm physical
        conveyor movement.
        """
        self._ensure_available()

        self._asset.relay_2 = True

        return self.get_state()

    def stop_conveyor(self) -> StationState:
        """Request conveyor stop only while online. No physical confirmation."""
        self._ensure_available()
        self._asset.relay_2 = False

        return self.get_state()

    def engage_stopper(self) -> StationState:
        """Request bottle-stopper engagement through OpenFactory.

        Activation is rejected unless OpenFactory currently
        reports OPTA availability as AVAILABLE.

        Actual stopper movement is not independently verified.
        """
        self._ensure_available()

        self._asset.relay_4 = True

        return self.get_state()

    def release_stopper(self) -> StationState:
        """Request stopper release only while online. No physical confirmation."""
        self._ensure_available()
        self._asset.relay_4 = False

        return self.get_state()

    def close(self) -> None:
        """Close the OpenFactory asset if it supports cleanup.

        Injected test assets may not implement close().
        """
        close_method = getattr(
            self._asset,
            "close",
            None,
        )

        if callable(close_method):
            close_method()
