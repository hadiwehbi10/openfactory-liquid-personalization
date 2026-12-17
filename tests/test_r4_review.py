"""Exercise browser permissions with a fake OpenFactory asset and a fake timer."""
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from liquid_personalization_app import app, r4_review
from liquid_personalization_app.station.openfactory_station import OpenFactoryStation

PREFIX = "/api/playground/"
KEY = "a"*64
HEADERS = {"Origin": "http://localhost", "X-R4-Review": KEY}


@pytest.fixture
def bench(monkeypatch, tmp_path):
    key = tmp_path / "review"
    key.write_text(sha256(KEY.encode()).hexdigest())
    monkeypatch.setattr(r4_review, "KEY", key)
    timer = Mock()
    monkeypatch.setattr(r4_review, "Timer", timer)
    monkeypatch.setenv("STATION_MODE", "real")
    monkeypatch.setenv("UNLOADED_R4_REVIEW", "1")
    monkeypatch.setenv("STATION_COMMANDS_ENABLED", "true")
    asset = SimpleNamespace(avail="AVAILABLE", relay_2=False, relay_4=False,
                            digital_input_i1=True, digital_input_i2=True)
    station = OpenFactoryStation(asset)
    monkeypatch.setattr(app, "get_station_backend", lambda: station)
    return app.create_app(test_mode=True).app.test_client(), asset, timer


def test_link_scoped(bench):
    client, asset, timer = bench
    assert client.get(PREFIX+"state").json["r4_review"] is None
    assert client.get(PREFIX+"state", headers=HEADERS).json["r4_review"] == "ready"
    for headers in ({}, dict(HEADERS, Origin="https://example.org"), {"X-R4-Review":"b"*64}):
        assert client.post(PREFIX+"stopper/engage", headers=headers).status_code == 403
    for path in ("conveyor/start","conveyor/stop"):
        assert client.post(PREFIX+path, headers=HEADERS).status_code == 403
    assert asset.relay_2 is False and asset.relay_4 is False
    timer.assert_not_called()


def test_manual_and_no_replay(bench):
    client, asset, timer = bench
    def post(action):
        return client.post(PREFIX+"stopper/"+action, headers=HEADERS).status_code
    assert post("engage") == 202 and asset.relay_4 is True
    assert post("engage") == 409
    assert post("release") == 202 and asset.relay_4 is False
    timer.return_value.cancel.assert_called_once()
    assert post("engage") == post("release") == 409


@pytest.mark.parametrize("available", [True,False])
def test_timeout_and_loss(bench,available):
    client, asset, timer = bench
    assert client.post(PREFIX+"stopper/engage",headers=HEADERS).status_code == 202
    if not available:
        asset.avail = "UNAVAILABLE"
    timer.call_args.args[1](*timer.call_args.kwargs["args"])
    assert asset.relay_4 is not available
    assert client.get(PREFIX+"state",headers=HEADERS).json["r4_review"] == ("finished" if available else "unknown")


def test_lockout(bench,monkeypatch):
    client, asset, timer = bench
    asset.avail = "UNAVAILABLE"
    assert client.post(PREFIX+"stopper/engage",headers=HEADERS).status_code == 409
    asset.avail = "AVAILABLE"
    asset.relay_2 = True
    assert client.post(PREFIX+"stopper/engage",headers=HEADERS).status_code == 409
    asset.relay_2 = False
    monkeypatch.setattr(r4_review,"WINDOW",0)
    assert client.post(PREFIX+"stopper/engage",headers=HEADERS).status_code == 403
    assert asset.relay_4 is False
    timer.assert_not_called()
