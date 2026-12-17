"""Offline regression tests for a dropped connection during stopper engagement."""
from types import SimpleNamespace

import pytest

from liquid_personalization_app import app
from liquid_personalization_app.station.openfactory_station import OpenFactoryStation

COMMANDS = ["conveyor/start", "conveyor/stop", "stopper/engage", "stopper/release"]


def client_for(monkeypatch, asset, *, enabled=False):
    monkeypatch.setenv("STATION_MODE", "real")
    monkeypatch.delenv("STATION_COMMANDS_ENABLED", raising=False)
    if enabled:
        monkeypatch.setenv("STATION_COMMANDS_ENABLED", "true")
    monkeypatch.setattr(app, "get_station_backend", lambda: OpenFactoryStation(asset))
    return app.create_app(test_mode=True).app.test_client()


def test_no_actuator_requests_by_default(monkeypatch):
    asset = SimpleNamespace(avail="AVAILABLE")
    client = client_for(monkeypatch, asset)
    for action in COMMANDS:
        assert client.post("/api/playground/" + action).status_code == 403
    assert vars(asset) == {"avail": "AVAILABLE"}
    assert client.get("/").status_code == 200
    assert b'data-station-mode="real"' in client.get("/playground").data


@pytest.mark.parametrize("status", ["UNAVAILABLE", None, "UNKNOWN", "invalid"])
def test_offline_controls_never_dispatch_or_show_false_release(monkeypatch, status):
    asset = SimpleNamespace(avail=status)
    client = client_for(monkeypatch, asset, enabled=True)
    for action in COMMANDS:
        assert client.post("/api/playground/" + action).status_code == 503
    assert vars(asset) == {"avail": status}
    state = client.get("/api/playground/state")
    assert state.status_code == 200
    assert state.cache_control.no_store
    for name in ("sensor1_detected", "sensor2_detected", "conveyor_running", "stopper_engaged"):
        assert state.json[name] is None


def test_online_command_never_confirms_physical_motion(monkeypatch):
    asset = SimpleNamespace(avail="AVAILABLE", relay_2=False, relay_4=False,
                            digital_input_i1=True, digital_input_i2=True)
    client = client_for(monkeypatch, asset, enabled=True)
    result = client.post("/api/playground/stopper/engage")
    assert result.status_code == 202
    assert result.json == {"outcome": "unconfirmed"}
    asset.avail = "UNAVAILABLE"
    assert client.post("/api/playground/stopper/release").status_code == 503
    assert asset.relay_4 is True
    asset.avail = "AVAILABLE"
    assert client.get("/api/playground/state").json["stopper_engaged"] is True


def test_simulation_and_order_preview_remain_independent(monkeypatch):
    monkeypatch.setenv("STATION_MODE", "simulation")
    monkeypatch.setenv("STATION_COMMANDS_ENABLED", "false")
    client = app.create_app(test_mode=True).app.test_client()
    assert client.get("/api/playground/state").json["commands_enabled"] is True
    assert client.post("/api/playground/stopper/engage").json["stopper_engaged"] is True
    assert client.post("/api/playground/stopper/release").json["stopper_engaged"] is False
