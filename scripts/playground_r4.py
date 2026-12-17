"""Install the local review build once, then open a supervised unloaded R4 session.

Run in the connectors dev container only after independent isolation of both
loads. Starts the existing assigned gateway. Never launches a relay command.
"""
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

APP = "liquid-personalization-app"
URL = "http://localhost/" + APP
ROOT = Path(__file__).resolve().parents[1]
BACKUP = APP + "-before-playground-v3"
IMAGE = APP + ":playground-v3"


def docker(*args, data=None):
    return subprocess.check_output(["docker", *args], input=data).decode().strip()


def inspect(name):
    return json.loads(docker("container", "inspect", name))[0]


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def build_review(baseline):
    """Give Docker a directory so it cannot parse app assets as instructions."""
    with TemporaryDirectory(prefix="ofa-r4-") as folder:
        context = Path(folder)
        for path in (ROOT / "src/liquid_personalization_app").rglob("*"):
            if path.is_file() and not path.is_symlink() and path.suffix in {".py", ".js", ".css", ".html"}:
                target = context / path.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        (context / "Dockerfile").write_text(
            f"FROM {baseline}\nCOPY src/ /opt/review/\nENV PYTHONPATH=/opt/review\n",
            encoding="utf-8",
        )
        docker("build", "--network=none", "--pull=false", "-t", IMAGE, str(context))


def install(current):
    cfg = current["Config"]
    require(current["State"]["Running"] and not current["Mounts"]
            and not current["HostConfig"]["PortBindings"]
            and set(current["NetworkSettings"]["Networks"]) == {"factory-net"}
            and current["HostConfig"]["RestartPolicy"]["Name"] == "no",
            "Unexpected running app configuration.")
    require("STATION_MODE=real" in cfg["Env"] and "OPENFACTORY_TEST_MODE=false" in cfg["Env"]
            and "STATION_COMMANDS_ENABLED=false" in cfg["Env"]
            and cfg["Labels"].get("io.openfactory.liquid.monitoring-default") == "1",
            "Expected the monitoring build.")
    if cfg["Image"] == IMAGE and "UNLOADED_R4_REVIEW=1" in cfg["Env"]:
        return
    # The initial offline deployment used an image ID instead of its tag.
    baseline = APP + ":monitoring-v1"
    previous = cfg["Image"] if cfg["Image"] in {APP + ":r4-review-v1", APP + ":playground-v2"} else baseline
    require(BACKUP not in docker("ps", "-a", "--format", "{{.Names}}").splitlines(),
            "Backup exists. Check the deployment.")
    require(docker("image", "inspect", "-f", "{{.Id}}", previous) == current["Image"],
            "The running image has changed.")
    print("Preparing the local playground build...", flush=True)
    build_review(baseline)
    docker("run", "--rm", "--pull=never", "--network", "none", "--entrypoint", "python",
           IMAGE, "-B", "-c", "from liquid_personalization_app import app; "
           "assert app.__file__.startswith('/opt/review/') and app.R4Review")
    labels = [arg for k, v in cfg["Labels"].items() for arg in ("--label", f"{k}={v}")]
    env = [v for v in cfg["Env"] if not v.startswith(("PYTHONPATH=", "UNLOADED_R4_REVIEW="))]
    new = docker("create", "--name", APP+"-r4-candidate", "--pull=never", "--network", "factory-net",
                 "--env-file", "/dev/stdin", "-e", "UNLOADED_R4_REVIEW=1", *labels, IMAGE,
                 data=("\n".join(env)+"\n").encode())
    old = current["Id"]
    docker("stop", old)
    try:
        docker("rename", old, BACKUP)
        docker("rename", new, APP)
        docker("start", new)
        for _ in range(35):
            try:
                with urlopen(URL + "/api/playground/state", timeout=2) as r:
                    state = json.load(r)
                if (state.get("station_mode") == "real" and state.get("commands_enabled") is False
                        and "r4_review" in state and state["r4_review"] is None):
                    return
            except (OSError, ValueError):
                pass
            time.sleep(1)
        raise RuntimeError("New site readiness failed.")
    except BaseException:
        # Only the verified monitoring container is eligible for restoration.
        if inspect(new)["State"]["Running"]:
            docker("stop", new)
        if inspect(new)["Name"] == "/" + APP:
            docker("rename", new, APP + "-r4-failed")
        if inspect(old)["Name"] != "/" + APP:
            docker("rename", old, APP)
        docker("start", old)
        raise


def main():
    require(inspect("opcua-gateway-2")["State"]["Status"] == "exited", "Check gateway 2.")
    require("opta-unloaded-r4-check" not in docker("ps", "--format", "{{.Names}}").splitlines(),
            "Direct test still active.")
    current = inspect(APP)
    # Do not replace a web process while it may have a pending release.
    if current["Config"]["Image"] != IMAGE:
        with urlopen(URL + "/api/playground/state", timeout=3) as r:
            state = json.load(r)
        require(state.get("station_mode") == "real" and state.get("commands_enabled") is False
                and state.get("opta_availability") == "AVAILABLE"
                and state.get("stopper_engaged") is False and state.get("conveyor_running") is False,
                "Upgrade paused. Need the live station available and R2 and R4 reporting OFF.")
    install(current)
    print("Connecting OpenFactory to the isolated Opta...", flush=True)
    if inspect("opcua-gateway-1")["State"]["Status"] == "exited":
        docker("start", "opcua-gateway-1")
    for _ in range(45):
        try:
            with urlopen(URL + "/api/playground/state", timeout=2) as r:
                state = json.load(r)
            if (state.get("opta_availability") == "AVAILABLE" and state.get("station_mode") == "real"
                    and state.get("commands_enabled") is False and state.get("conveyor_running") is False
                    and state.get("stopper_engaged") is False):
                break
        except (OSError, ValueError):
            pass
        time.sleep(1)
    else:
        raise SystemExit("No link issued. Need OPTA available and both reported outputs off.")
    token = secrets.token_hex(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    docker("exec", APP, "python", "-c",
           "import os,sys,tempfile; f=tempfile.NamedTemporaryFile(dir='/dev/shm',delete=False); "
           "f.write(sys.argv[1].encode()); f.close(); os.replace(f.name,'/dev/shm/ofa-unloaded-r4.sha256')",
           digest)
    print("Private 30-minute unloaded R4 session. Both loads must stay isolated.")
    print(URL + "/playground?review=1#r4=" + token)


if __name__ == "__main__":
    main()
