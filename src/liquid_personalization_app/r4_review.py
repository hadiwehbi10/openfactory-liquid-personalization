"""One unloaded R4 check per supervised lab session, never armed on startup.

The lab must isolate both actuator circuits. No network request, timer, or
reported state provides physical isolation or a guaranteed release.
"""
from hashlib import sha256
from pathlib import Path
import secrets
from threading import Lock, Timer
import time

from flask import request

KEY = Path("/dev/shm/ofa-unloaded-r4.sha256")
WINDOW = 300
RELEASE_DELAY = 5


class R4Review:
    def __init__(self):
        self.lock = Lock()
        self.phase = "ready"
        self.timer = None
        self.fingerprint = None

    def allowed(self):
        key = request.headers.get("X-R4-Review", "")
        if len(key) != 64 or request.host.split(":")[0] not in {"localhost", "127.0.0.1"}:
            return False
        digest = sha256(key.encode()).hexdigest()
        if self.fingerprint:
            # Preserve access to Release if the activation window expires.
            return secrets.compare_digest(digest, self.fingerprint)
        try:
            return (0 <= time.time() - KEY.stat().st_mtime < WINDOW
                    and secrets.compare_digest(digest, KEY.read_text().strip()))
        except (OSError, ValueError):
            return False

    def status(self):
        return self.phase if self.allowed() else None

    def release(self, station):
        with self.lock:
            if self.phase != "engaged":
                return {"error": "No active check"}, 409
            self.phase = "ending"
            self.timer.cancel()
            try:
                station.release_stopper()
            except Exception:
                self.phase = "unknown"
                return {"error": "Release unconfirmed. Keep loads isolated."}, 503
            self.phase = "finished"
            return {"outcome": "unconfirmed"}, 202

    def command(self, action, backend):
        if action not in ("engage_stopper", "release_stopper") or not self.allowed():
            return {"error": "Monitoring only"}, 403
        if request.headers.get("Origin") != "http://" + request.host:
            return {"error": "Use the local playground"}, 403
        if action == "release_stopper":
            return self.release(backend())
        with self.lock:
            if self.phase != "ready" or not self.allowed():
                return {"error": "Check closed"}, 409
            station = backend()
            state = station.get_state()
            if (state.get("opta_availability") != "AVAILABLE"
                    or state.get("stopper_engaged") is not False
                    or state.get("conveyor_running") is not False):
                return {"error": "Both relays must report off and OPTA must be available"}, 409
            # Consume the only activation before issuing any write. Never replay it.
            self.fingerprint = sha256(request.headers["X-R4-Review"].encode()).hexdigest()
            self.phase = "engaged"
            self.timer = Timer(RELEASE_DELAY, self.release, args=(station,))
            self.timer.daemon = True
            self.timer.start()
            station.engage_stopper()
            return {"outcome": "unconfirmed"}, 202
