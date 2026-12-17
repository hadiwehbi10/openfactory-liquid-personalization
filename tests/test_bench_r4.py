"""Test on fakes only, with no Docker daemon or control network."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

spec = importlib.util.spec_from_file_location("bench", Path(__file__).resolve().parents[1] / "scripts/bench_r4.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def node(number, *states):
    item = AsyncMock()
    item.nodeid = f"ns=0;i={50076 + number}"
    item.read_display_name.return_value = SimpleNamespace(Text=f"Relay {number}")
    item.read_value.side_effect = states
    return item


def run(monkeypatch, conveyor, relay):
    monkeypatch.setattr(bench.asyncio, "sleep", AsyncMock())
    fake = MagicMock()
    fake.get_node.side_effect = {conveyor.nodeid: conveyor, relay.nodeid: relay}.__getitem__
    try:
        return asyncio.run(bench.check_r4(fake))
    finally:
        conveyor.write_value.assert_not_called()


def test_readback(monkeypatch):
    relay = node(4, False, True, False)
    assert "OFF, ON, OFF" in run(monkeypatch, node(2, False), relay)
    assert [c.args for c in relay.write_value.await_args_list] == [(True,), (False,)]


@pytest.mark.parametrize("r2,r4", [(True, False), (False, True), (None, False), (False, None)])
def test_no_start_when_busy_or_unknown(monkeypatch, r2, r4):
    relay = node(4, r4)
    assert "Blocked" in run(monkeypatch, node(2, r2), relay)
    relay.write_value.assert_not_called()


def test_wrong_mapping(monkeypatch):
    relay = node(4, False)
    relay.read_display_name.return_value.Text = "Relay 1"
    assert "Blocked" in run(monkeypatch, node(2, False), relay)
    relay.write_value.assert_not_called()


@pytest.mark.parametrize("fail_on", [True, False])
def test_attempt_off_after_fault_without_replaying(monkeypatch, fail_on):
    relay = node(4, False, ConnectionError())
    if fail_on:
        relay.write_value.side_effect = [ConnectionError(), None]
    with pytest.raises(ConnectionError):
        run(monkeypatch, node(2, False), relay)
    assert [c.args for c in relay.write_value.await_args_list] == [(True,), (False,)]


def test_off_not_verified(monkeypatch):
    assert "unconfirmed" in run(monkeypatch, node(2, False), node(4, False, True, True))


def test_blocks_running_gateway(monkeypatch):
    monkeypatch.setattr(bench.subprocess, "check_output", lambda *args, **kwargs: "running\nexited\n")
    launch = MagicMock()
    monkeypatch.setattr(bench.subprocess, "run", launch)
    assert "Blocked" in bench.run_once()
    launch.assert_not_called()


def test_script_compiles_and_uses_local_image(monkeypatch):
    monkeypatch.setattr(bench.subprocess, "check_output", lambda *args, **kwargs: "exited\nexited\n")
    launch = MagicMock(return_value=SimpleNamespace(returncode=1, stderr="offline", stdout=""))
    monkeypatch.setattr(bench.subprocess, "run", launch)
    assert "unknown" in bench.run_once()
    launch.assert_called_once()
    args, kwargs = launch.call_args
    assert "--pull=never" in args[0] and "opcua-gateway:latest" in args[0]
    compile(kwargs["input"], "<probe>", "exec")
