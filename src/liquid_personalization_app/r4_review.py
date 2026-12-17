"""Supervised, physically unloaded R4 sessions. Never arm at app startup.

Relay readbacks are software observations. Keep both actuator circuits
isolated. A host timer cannot ensure release during a communication fault.
"""
from hashlib import sha256
from pathlib import Path
import secrets
from threading import Lock, Timer
import time

from flask import request

KEY = Path("/dev/shm/ofa-unloaded-r4.sha256")
WINDOW = 30 * 60
RELEASE_DELAY = 5
SETTLE = 1.0


class R4Review:
    def __init__(self):
        self.lock = Lock()
        self.phase = "ready"
        self.timer = None
        self.owner = None
        self.cycle = secrets.token_hex(16)
        self.saw_on = False
        self.failed = False
        self.off_since = None

    def allowed(self):
        key = request.headers.get("X-R4-Review", "")
        if len(key) != 64 or request.host.split(":")[0] not in {"localhost", "127.0.0.1"}:
            return False
        digest = sha256(key.encode()).hexdigest()
        if self.owner:
            # Never deny a pending Release because the session expired.
            return secrets.compare_digest(digest, self.owner)
        try:
            return (0 <= time.time() - KEY.stat().st_mtime < WINDOW
                    and secrets.compare_digest(digest, KEY.read_text().strip()))
        except (OSError, ValueError):
            return False

    def status(self, read):
        with self.lock:
            try:
                snapshot = read()
            except Exception:
                if self.owner:
                    self.failed = True
                raise
            if self.owner:
                self.observe(snapshot)
            if not self.allowed():
                return snapshot, None, None
            return snapshot, self.phase, self.cycle

    def observe(self, state):
        on = state.get("stopper_engaged")
        if (state.get("opta_availability") != "AVAILABLE" or type(on) is not bool
                or state.get("conveyor_running") is not False):
            self.failed = True
        if self.phase == "engaged":
            self.saw_on |= on is True
        elif self.phase == "releasing":
            now = time.monotonic()
            if self.failed or now - self.released_at > 10:
                self.phase = "unknown"
            elif on is True:
                self.off_since = None
            elif self.off_since is None:
                self.off_since = now
            elif now - self.off_since >= SETTLE:
                # A new nonce prevents a stale or duplicate POST from re-engaging.
                self.cycle = secrets.token_hex(16)
                self.owner = None
                self.phase = "ready"

    def release(self, station, cycle):
        with self.lock:
            if self.phase != "engaged" or cycle != self.cycle:
                return {"error": "No active cycle"}, 409
            self.timer.cancel()
            self.phase = "unknown"
            try:
                station.release_stopper()
            except Exception:
                return {"error": "Release unconfirmed. Keep loads isolated."}, 503
            if self.saw_on and not self.failed:
                self.phase = "releasing"
                self.released_at = time.monotonic()
                self.off_since = None
            return {"outcome": "unconfirmed"}, 202

    def command(self, action, backend):
        if action not in ("engage_stopper", "release_stopper") or not self.allowed():
            return {"error": "Monitoring only"}, 403
        if request.headers.get("Origin") != "http://" + request.host:
            return {"error": "Use the local playground"}, 403
        cycle = request.headers.get("X-R4-Cycle", "")
        if action == "release_stopper":
            return self.release(backend(), cycle)
        with self.lock:
            if self.phase != "ready" or cycle != self.cycle or not self.allowed():
                return {"error": "Session or cycle closed"}, 409
            station = backend()
            state = station.get_state()
            if (state.get("opta_availability") != "AVAILABLE"
                    or state.get("stopper_engaged") is not False
                    or state.get("conveyor_running") is not False):
                return {"error": "Both relays must report off and OPTA must be available"}, 409
            self.owner = sha256(request.headers["X-R4-Review"].encode()).hexdigest()
            self.phase = "engaged"
            self.saw_on = False
            self.timer = Timer(RELEASE_DELAY, self.release, args=(station, cycle))
            self.timer.daemon = True
            self.timer.start()
            try:
                station.engage_stopper()
            except Exception:
                self.failed = True
                raise
            return {"outcome": "unconfirmed"}, 202
