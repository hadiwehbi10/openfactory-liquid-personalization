"""Test startup without a daemon, network, or the physical station."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "start_lab_web.sh"


def launch(tmp_path, label="1", commands="false", running="exited", web="ok"):
    def stub(name, script):
        file = tmp_path / name
        file.write_text("#!/bin/bash\nset -eu\n" + script)
        file.chmod(0o755)

    stub("sleep", "true")
    stub("docker", """
echo "$*" >> calls
case "$1" in
  inspect) case "$3" in
    *Labels*) echo "$LABEL" ;;
    *Env*) echo STATION_MODE=real; echo "STATION_COMMANDS_ENABLED=$COMMANDS" ;;
    *Health*) echo healthy ;;
    *Status*) echo "$RUNNING" ;;
    *) exit 2 ;;
    esac ;;
  run) python - ;;
  info|start) ;;
  *) exit 2 ;;
esac
""")
    stub("curl", """
# The external Traefik router requires a localhost Host header.
[[ "${!#}" == http://localhost/liquid-personalization-app/* ]] || exit 2
case "${!#}" in
  */health) echo '{"status":"ok"}' ;;
  */playground/state) echo '{"station_mode":"real","commands_enabled":false,"opta_availability":"UNAVAILABLE"}' ;;
  */playground) [[ "$WEB" == ok ]] && echo 'data-station-mode="real"' ;;
  */) echo "Create product order" ;;
  *) exit 2 ;;
esac
""")
    pkg = tmp_path / "openfactory"
    pkg.mkdir()
    (pkg / "__init__.py").touch()
    (pkg / "kafka.py").write_text("""
import time
time.sleep = lambda _: None
class KSQLDBClient:
    def __init__(self, url):
        self.count = 0
    def query(self, sql):
        assert sql.startswith('SELECT ')
        self.count += 1
        with open('calls', 'a') as stream:
            print('query', self.count, file=stream)
        if self.count == 6:
            raise RuntimeError("40001")
""")
    env = dict(os.environ, PATH=f"{tmp_path}:{Path(sys.executable).parent}:{os.environ['PATH']}",
               LABEL=label, COMMANDS=commands, RUNNING=running, WEB=web)
    result = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=12)
    return result, (tmp_path / "calls").read_text()


def test_readiness_streak_restarts_after_failure(tmp_path):
    result, calls = launch(tmp_path)
    assert result.returncode == 0, result.stderr
    assert calls.index("query 21") < calls.index("start asset_forwarder")
    assert "start liquid-personalization-app" in calls
    assert "start opcua-gateway" not in calls
    assert "UNAVAILABLE" in result.stdout
    assert "http://localhost/liquid-personalization-app/playground" in result.stdout


def test_repeat_launch_leaves_running_services_alone(tmp_path):
    result, calls = launch(tmp_path, running="running")
    assert result.returncode == 0
    assert "start " not in calls


@pytest.mark.parametrize("label, commands", [("0", "false"), ("1", "true")])
def test_skip_legacy_or_write_enabled_application(tmp_path, label, commands):
    result, calls = launch(tmp_path, label, commands)
    assert result.returncode != 0
    assert "start " not in calls


def test_missing_playground_fails_even_with_healthy_api(tmp_path):
    result, _ = launch(tmp_path, web="down")
    assert result.returncode != 0
    assert "Traefik" in result.stderr
