"""No network or hardware. Test the guarded scope endpoint with a fake asset."""
from hashlib import sha256
from types import SimpleNamespace

import pytest

from liquid_personalization_app import app, r4_review
from liquid_personalization_app.station.openfactory_station import OpenFactoryStation

POST = "/api/playground/conveyor/scope"
GET = "/api/playground/state"
HEADERS = {"Origin": "http://localhost", "X-R4-Review": "a"*64}
DATA = {"ticket": 128, "duty": 40}


@pytest.fixture
def setup_scope(monkeypatch, tmp_path):
    key = tmp_path / "scope"
    key.write_text(sha256(b"a"*64).hexdigest())
    monkeypatch.setattr(r4_review, "KEY", key)
    monkeypatch.setenv("STATION_MODE", "real")
    monkeypatch.setenv("STATION_COMMANDS_ENABLED", "true")
    monkeypatch.delenv("UNLOADED_R4_REVIEW", raising=False)
    monkeypatch.setenv("UNLOADED_PWM_REVIEW", "1")
    asset = SimpleNamespace(avail="AVAILABLE", digital_input_i1=True, digital_input_i2=True,
                            relay_2=False, relay_4=False, pwm_bench_status="128", pwm_bench_request=0)
    monkeypatch.setattr(app, "get_station_backend", lambda: OpenFactoryStation(asset))
    return app.create_app(test_mode=True).app.test_client(), asset


def test_scope_is_separate(setup_scope):
    client, asset = setup_scope
    assert client.get(GET).json["scope"] is None
    assert client.get(GET, headers=HEADERS).json["scope"] == {"ticket":128, "duty":0}
    assert b"Pulse 2 s" in client.get("/playground").data
    assert b"Pulse 2 s" not in client.get("/playground?mode=simulation").data
    for path in ("conveyor/start", "conveyor/stop", "stopper/engage", "stopper/release"):
        assert client.post("/api/playground/"+path, headers=HEADERS).status_code == 403
    for headers in ({}, dict(HEADERS, Origin="http://example.org")):
        assert client.post(POST, json=DATA, headers=headers).status_code == 403
    assert not asset.pwm_bench_request


def test_scope_repeat_and_stop(setup_scope):
    client, asset = setup_scope
    assert client.post(POST, headers=HEADERS, json=DATA).status_code == 202
    assert asset.pwm_bench_request == 168
    assert client.post(POST, headers=HEADERS, json=DATA).status_code == 409
    asset.pwm_bench_status = 168
    assert client.get(GET, headers=HEADERS).json["scope"] == {"ticket": 0, "duty":40}
    assert client.post(POST, headers=HEADERS, json={"ticket":0, "duty":0}).status_code == 202
    assert not asset.pwm_bench_request
    asset.pwm_bench_status = 256
    assert client.post(POST, headers=HEADERS, json=DATA).status_code == 409
    assert client.post(POST, headers=HEADERS, json=dict(DATA, ticket=256)).status_code == 202
    assert asset.pwm_bench_request == 296 and not asset.relay_2 and not asset.relay_4


@pytest.mark.parametrize("changes", [{"avail":"UNAVAILABLE"}, {"relay_2":True}, {"relay_4":True},
                                     {"pwm_bench_status":None}, {"pwm_bench_status":True},
                                     {"pwm_bench_status":168}, {"pwm_bench_request":None}])
def test_scope_blocks_invalid_state(setup_scope, changes):
    client, asset = setup_scope
    vars(asset).update(changes)
    assert client.post(POST, headers=HEADERS, json=DATA).status_code in (409,503)
    assert not asset.pwm_bench_request


@pytest.mark.parametrize("bad", [1.5, -1, 101, True, "10", None])
def test_invalid_duty(setup_scope, bad):
    client, asset = setup_scope
    assert client.post(POST, headers=HEADERS, json=dict(DATA, duty=bad)).status_code == 400
    assert not asset.pwm_bench_request


def test_conflicting_modes_closed(setup_scope, monkeypatch):
    monkeypatch.setenv("UNLOADED_R4_REVIEW", "1")
    for flag in ("1", "0"):
        monkeypatch.setenv("UNLOADED_PWM_REVIEW", flag)
        client = app.create_app(test_mode=True).app.test_client()
        assert client.post(POST, headers=HEADERS, json=DATA).status_code == 403
        assert client.post("/api/playground/conveyor/start", headers=HEADERS).status_code == 403
